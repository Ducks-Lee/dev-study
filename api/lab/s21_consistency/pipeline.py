"""15단계: 이 컴퓨터에서 도는 배포 파이프라인. 표현 계층(명령줄)이다. 흐름은 deploy/bluegreen.py, Docker 는 deploy/ops.py.

    python pipeline.py                       모든 단계(빠른 시험부터)
    python pipeline.py --seed                처음 배포 때 예제 데이터를 넣는다. DB 의 업무 표가 모두 비어 있을 때만 된다
    python pipeline.py --skip-tests          시험과 비밀 값 찾기를 건너뛴다(실험에서 같은 코드를 여러 번 올릴 때)
    python pipeline.py --context <폴더> --suffix broken-ready   다른 소스 폴더로 이미지를 만든다(일부러 고장 낸 버전 실험)
    python pipeline.py --rollback            직전에 성공한 버전(previous_good 태그)을 같은 파랑-초록 순서로 다시 올린다.
                                             시험, 빌드, 마이그레이션은 하지 않는다(이미지는 태그로 남아 있다)
    python pipeline.py --force-unlock        남은 잠금 파일을 지우고 시작한다(다른 배포가 정말 없을 때만)

단계(앞 단계가 실패하면 뒤 단계로 가지 않는다)
1. 빠른 시험      python run_tests.py fast
2. 비밀 값 찾기   python secret_scan.py api/lab/s21_consistency (허용 아닌 것이 있으면 실패)
3. 이미지 만들기  books-api:<태그>, books-fakes:<태그>. 태그는 git 커밋 앞 7자리. 커밋하지 않은 변경이 있으면
                  -dirty-<내용 해시 8자리>를 붙인다(같은 커밋 위의 다른 변경이 같은 태그를 덮지 않게). 이미지 ID 를 상태 파일에 적는다
4. 묶음 준비      비밀 값 파일, 컨테이너 사용자(uid 10001)가 비밀 값 파일을 읽을 수 있는지, DB, 프록시
5. 마이그레이션   docker compose run --rm migrate (한 번 돌고 끝나는 작업. 표 구조를 최신으로)
6. 배포           파랑-초록. 새 색 → 준비 확인 → 스모크 → 넘기기 → 지켜보기 → 배포 뒤 확인(프록시를 거쳐) → 이전 색 멈추기.
                  지켜보기나 배포 뒤 확인이 실패하면 이전 색으로 되돌리고, 이전 버전이 프록시로 응답하는지 확인한다
7. 작업자 바꾸기  worker, smtp 를 새 태그로. 결과는 서버 배포와 따로 적는다(worker_ok)
마지막 줄에 결과를 JSON 한 줄로 찍는다. 종료 코드: 성공 0, 막힘·되돌림·작업자 실패 1, 앞 단계 실패 2, 되돌리기 실패 3.

GitHub Actions 예시(ci/github-actions.yml)는 1–3단계를 원격 실행기에서, 5–6단계를 배포 대상에서 돌리는 모양이다. 저장소 맨 위
.github/ 에 두지 않았다(두면 원격 저장소에 올리는 순간 실제로 돈다).
"""

import argparse
import ctypes
import hashlib
import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

from deploy import backup, bluegreen
from deploy.ops import COLORS, DockerOps

HERE = Path(__file__).resolve().parent
SECRET_NAMES = ("database_url", "jwt_secret", "csrf_secret", "cursor_secret")


# --- 태그 ---
def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=HERE, capture_output=True, text=True, check=True,
                          encoding="utf-8", errors="replace").stdout


def content_hash(context: Path) -> str:
    """커밋하지 않은 내용의 해시 8자리. 이 폴더면 git 의 변경(diff)과 추적하지 않는 파일, 다른 폴더면 그 폴더의 모든 파일."""
    h = hashlib.sha256()
    if context == HERE:
        h.update(subprocess.run(["git", "diff", "HEAD", "--binary", "--", "."], cwd=HERE, capture_output=True,
                                check=True).stdout)
        files = sorted(_git("ls-files", "--others", "--exclude-standard", "--", ".").splitlines())
        paths = [HERE / f for f in files]
    else:
        paths = sorted(p for p in context.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    for p in paths:
        h.update(str(p.relative_to(context if context != HERE else HERE)).replace("\\", "/").encode())
        h.update(p.read_bytes())
    return h.hexdigest()[:8]


def image_tag(context: Path = HERE, suffix: str = "") -> str:
    """git 커밋 앞 7자리. 커밋하지 않은 변경이 있거나 다른 폴더로 만들면 -dirty-<내용 해시>. suffix 는 실험용 이름."""
    sha = _git("rev-parse", "--short=7", "HEAD").strip()
    dirty = _git("status", "--porcelain", "--", ".").strip()
    tag = sha + (f"-dirty-{content_hash(context)}" if dirty or context != HERE else "")
    return f"{tag}-{suffix}" if suffix else tag


# --- 명령 실행 ---
def run(cmd: list[str], cwd: Path = HERE, timeout: float = 1800) -> tuple[bool, str]:
    res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                         env={**os.environ, "PYTHONIOENCODING": "utf-8", "MSYS_NO_PATHCONV": "1"})
    tail = (res.stdout + res.stderr).strip().splitlines()[-3:]
    return res.returncode == 0, " / ".join(tail)


def build(tag: str, context: Path = HERE, no_cache: bool = False) -> tuple[bool, str]:
    extra = ["--no-cache"] if no_cache else []
    ok, out = run(["docker", "build", "-q", *extra, "-t", f"books-api:{tag}", "--build-arg", f"APP_VERSION={tag}", "."], context)
    if not ok:
        return ok, out
    return run(["docker", "build", "-q", *extra, "--target", "fakes", "-t", f"books-fakes:{tag}", "--build-arg", f"APP_VERSION={tag}", "."], context)


def record_image(ops: DockerOps, tag: str) -> tuple[bool, str]:
    """만든 이미지의 ID 를 상태 파일에 적는다. 되돌릴 때 같은 태그가 다른 이미지로 바뀌었는지 이 값으로 알아낸다."""
    image = ops.image_id(f"books-api:{tag}")
    if not image:
        return False, "이미지 ID 를 읽지 못함"
    state = ops.load_state()
    state.images[tag] = image
    ops.save_state(state)
    return True, image


def check_image(ops: DockerOps, tag: str) -> tuple[bool, str]:
    """되돌릴 태그의 이미지가 처음 배포할 때와 같은가."""
    want = ops.load_state().images.get(tag)
    have = ops.image_id(f"books-api:{tag}")
    if have is None:
        return False, f"books-api:{tag} 이미지가 없음"
    if want is None:
        return True, f"처음 배포 때 적은 이미지 ID 가 없어 비교하지 못함(지금 {have[:19]})"
    if want != have:
        return False, f"books-api:{tag} 가 다른 이미지로 바뀜(적은 것 {want[:19]}, 지금 {have[:19]})"
    return True, f"이미지 ID 같음 {have[:19]}"


# --- 묶음 준비 ---
def secrets_readable(ops: DockerOps, tag: str) -> tuple[bool, str]:
    """서버와 같은 사용자(uid 10001)로 컨테이너를 하나 띄워 비밀 값 파일을 모두 읽어 본다. 값은 찍지 않고 길이가 0 이 아닌지만 본다."""
    code = ("import os,sys\n"
            f"names={SECRET_NAMES!r}\n"
            "bad=[n for n in names if not os.access('/run/secrets/'+n, os.R_OK) or os.path.getsize('/run/secrets/'+n)==0]\n"
            "print('uid', os.getuid(), '읽지 못함' if bad else '모두 읽음', ','.join(bad))\n"
            "sys.exit(1 if bad else 0)")
    res = ops.compose(ops.env_for(ops.load_state(), BLUE_TAG=tag), "--profile", "blue", "run", "--rm", "--no-deps", "-T",
                      "--entrypoint", "python", "blue1", "-c", code, check=False, timeout=120)
    return res.returncode == 0, (res.stdout.strip() or res.stderr.strip()[-200:])


def prepare(ops: DockerOps, tag: str) -> tuple[bool, str]:
    """묶음의 바탕(비밀 값 파일, 프록시 설정, DB, 프록시)을 준비한다. 이미 있으면 그대로 둔다."""
    ok, out = run([sys.executable, "deploy/make_secrets.py"])
    if not ok:
        return False, "비밀 값 파일을 만들지 못함: " + out
    ok, detail = secrets_readable(ops, tag)
    if not ok:
        return False, "컨테이너 사용자가 비밀 값 파일을 읽지 못함: " + detail
    state = ops.load_state()
    if not ops.upstream_file.exists():
        ops.write_upstream(state.active or "blue")
    ops.compose(ops.env_for(state), "up", "-d", "db", "proxy")
    return True, f"비밀 값 파일({detail}), DB, 프록시"


def migrate(ops: DockerOps, tag: str) -> tuple[bool, str]:
    res = ops.migrate(ops.env_for(ops.load_state(), MIGRATE_TAG=tag))
    tail = (res.stdout + res.stderr).strip().splitlines()[-1:] if res.returncode else res.stdout.strip().splitlines()[-1:]
    return res.returncode == 0, " / ".join(tail)


def business_rows(ops: DockerOps) -> dict[str, int]:
    """업무 표마다 행 수(마이그레이션 번호 표는 뺀다)."""
    counts = backup.table_counts(ops, ops.env_for(ops.load_state()), "library")
    return {t: n for t, n in counts.items() if t != "alembic_version"}


def seed(ops: DockerOps, tag: str) -> tuple[bool, str]:
    """예제 데이터를 넣는다(표를 비우고 넣는다). 업무 표가 모두 비어 있을 때만 한다(2회차 교차검토 반영: 전에는 "성공한 배포가
    없음"만 봐서, 첫 배포가 실패한 뒤 쌓인 데이터를 지울 수 있었다). 비밀번호는 이번 실행에서만 쓰는 무작위 값이다."""
    rows = business_rows(ops)
    used = {t: n for t, n in rows.items() if n}
    if used:
        return False, "업무 표에 데이터가 있어 넣지 않음: " + ", ".join(f"{t} {n}행" for t, n in sorted(used.items()))
    env = {**ops.env_for(ops.load_state(), MIGRATE_TAG=tag), "BOOKS_SEED_PASSWORD": secrets.token_urlsafe(16)}
    res = ops.compose(env, "--profile", "ops", "run", "--rm", "-e", "BOOKS_SEED_PASSWORD", "migrate", "python", "setup_db.py",
                      "--seed", check=False)
    if res.returncode != 0:
        return False, "예제 데이터 넣기 실패: " + (res.stderr.strip().splitlines() or ["?"])[-1]
    return True, f"빈 표 {len(rows)}개에 넣음"


def update_worker(ops: DockerOps, tag: str, settle: float = 3.0) -> tuple[bool, str]:
    """작업자를 새 태그로 바꾼다. 뜬 직후와 settle 초 뒤 두 번 본다(뜨자마자 DB 접속 등에서 죽는 것을 잡으려고).
    결과는 서버 배포의 성공(last_good)과 따로 worker_ok 에 적는다."""
    state = ops.load_state()
    state.worker = tag
    env = ops.env_for(state)
    ops.up(env, ("smtp", "worker"))
    first = ops.container_state(env, "worker")
    time.sleep(settle)
    second = ops.container_state(env, "worker")
    ok = first.startswith("running") and second.startswith("running") and "Restarting" not in second
    state = ops.load_state()
    state.worker, state.worker_ok = tag, ok
    ops.save_state(state)
    return ok, f"worker, smtp → {tag}" if ok else f"작업자가 떠 있지 않음: {second}"


# --- 잠금 ---
def pid_alive(pid: int) -> bool:
    if os.name == "nt":  # Windows 에서 os.kill(pid, 0) 은 확인이 아니라 Ctrl+C 신호를 보낸다
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def acquire_lock(ops: DockerOps, force: bool = False) -> tuple[Path | None, str]:
    """배포 두 개가 동시에 같은 상태 파일과 프록시를 바꾸지 않게 한다. 잠금 파일에 프로세스 번호를 적는다.
    남은 잠금은 그 번호의 프로세스가 없으면 안내를 찍고 지운다. 살아 있으면 거절한다(--force-unlock 이면 지운다)."""
    ops.state_dir.mkdir(parents=True, exist_ok=True)
    lock = ops.state_dir / "deploy.lock"
    note = ""
    if lock.exists():
        try:
            holder = int(lock.read_text(encoding="utf-8").strip() or "0")
        except ValueError:
            holder = 0
        if force:
            lock.unlink()
            note = f"잠금을 강제로 지움(프로세스 {holder})"
        elif holder and pid_alive(holder):
            return None, f"다른 배포가 진행 중(프로세스 {holder}, {lock})"
        else:
            lock.unlink()
            note = f"남은 잠금을 지움: 프로세스 {holder} 는 이미 없다(도구가 강제로 끝난 흔적. 상태는 프록시를 기준으로 맞춘다)"
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return None, "다른 배포가 방금 잠금을 잡음"
    os.write(fd, str(os.getpid()).encode())
    os.close(fd)
    return lock, note


def positive(text: str) -> float:
    value = float(text)
    if value <= 0:
        raise argparse.ArgumentTypeError("0보다 커야 한다")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description="15단계 배포 파이프라인")
    parser.add_argument("--skip-tests", action="store_true")
    parser.add_argument("--context", type=Path, default=HERE, help="이미지를 만들 소스 폴더(기본: 이 폴더)")
    parser.add_argument("--suffix", default="", help="태그 끝에 붙일 이름(실험용)")
    parser.add_argument("--watch", type=positive, default=20.0, help="넘긴 뒤 지켜볼 초(0보다 커야 한다)")
    parser.add_argument("--ready-timeout", type=positive, default=40.0, help="새 색의 준비 확인을 기다릴 최대 초")
    parser.add_argument("--seed", action="store_true", help="처음 배포 때 예제 데이터를 넣는다(업무 표가 모두 비어 있을 때만)")
    parser.add_argument("--rollback", action="store_true", help="직전에 성공한 버전으로 되돌린다")
    parser.add_argument("--force-unlock", action="store_true", help="남은 잠금을 지우고 시작한다")
    args = parser.parse_args()

    ops = DockerOps()
    lock, note = acquire_lock(ops, args.force_unlock)
    if lock is None:
        print(json.dumps({"outcome": note, "stages": []}, ensure_ascii=False))
        return 2
    if note:
        print(note, flush=True)
    try:
        return run_pipeline(args, ops)
    finally:
        lock.unlink(missing_ok=True)


def run_pipeline(args, ops: DockerOps) -> int:
    if args.rollback:
        if args.seed:
            print(json.dumps({"outcome": "--rollback 과 --seed 는 함께 쓰지 않는다", "stages": []}, ensure_ascii=False))
            return 2
        tag = ops.load_state().previous_good
        if not tag:
            print(json.dumps({"outcome": "되돌릴 버전이 없음", "stages": []}, ensure_ascii=False))
            return 2
    else:
        tag = image_tag(args.context.resolve(), args.suffix)
    stages: list[dict] = []
    result = {"tag": tag, "args": {k: str(v) for k, v in vars(args).items()}, "stages": stages}

    def stage(name: str, fn) -> bool:
        started = time.monotonic()
        try:
            ok, detail = fn()
        except Exception as e:  # 단계 하나가 예외로 멈춰도 결과 줄은 찍는다
            ok, detail = False, f"{type(e).__name__}: {e}"
        stages.append({"name": name, "ok": ok, "seconds": round(time.monotonic() - started, 2), "detail": detail})
        print(f"[{'통과' if ok else '실패'}] {name} ({stages[-1]['seconds']}초) {detail}", flush=True)
        return ok

    def finish(code: int, outcome: str) -> int:
        result["outcome"] = outcome
        print(json.dumps(result, ensure_ascii=False))
        return code

    if args.rollback:
        # 이미 만든 이미지와 이미 올린 표 구조를 쓴다. 되돌리는 버전이 지금 표 구조를 받지 못하면 준비 확인에서 막힌다
        if not stage("이미지 확인", lambda: check_image(ops, tag)):
            return finish(2, "되돌릴 이미지가 처음 배포 때와 다름")
    elif not args.skip_tests:
        if not stage("빠른 시험", lambda: run([sys.executable, "run_tests.py", "fast"])):
            return finish(2, "시험 실패")
        if not stage("비밀 값 찾기", lambda: run([sys.executable, "secret_scan.py", "api/lab/s21_consistency"])):
            return finish(2, "비밀 값 의심")
    if not args.rollback:
        if not stage("이미지 만들기", lambda: build(tag, args.context.resolve())):
            return finish(2, "빌드 실패")
        if not stage("이미지 ID 적기", lambda: record_image(ops, tag)):
            return finish(2, "이미지 ID 를 적지 못함")
        if not stage("묶음 준비", lambda: prepare(ops, tag)):
            return finish(2, "준비 실패")
        if not stage("마이그레이션", lambda: migrate(ops, tag)):
            return finish(2, "마이그레이션 실패")
    if args.seed and not stage("예제 데이터", lambda: seed(ops, tag)):
        return finish(2, "예제 데이터를 넣지 않음")

    report = None

    def do_deploy():
        nonlocal report
        report = bluegreen.deploy(tag, ops, bluegreen.Plan(ready_timeout=args.ready_timeout, watch_seconds=args.watch))
        result["deploy"] = {"outcome": report.outcome, "reason": report.reason, "color": report.color,
                            "judged": report.judged, "warnings": report.warnings,
                            "rollback_seconds": report.rollback_seconds, "restored_seconds": report.restored_seconds,
                            "steps": [vars(s) for s in report.steps]}
        return report.ok, f"{report.outcome}: {report.reason}"
    if not stage("배포(파랑-초록)", do_deploy):
        if report is None:
            return finish(2, "배포 도구 오류")
        return finish(3 if report.outcome == bluegreen.ROLLBACK_FAILED else 1, report.outcome)
    if not stage("작업자 바꾸기", lambda: update_worker(ops, tag)):
        return finish(1, "작업자 바꾸기 실패(서버는 새 버전)")
    return finish(0, "성공" if report.judged else "성공(지켜보기는 판단 불가: 표본 부족)")


if __name__ == "__main__":
    sys.exit(main())
