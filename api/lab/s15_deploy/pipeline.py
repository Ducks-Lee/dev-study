"""15단계: 이 컴퓨터에서 도는 배포 파이프라인. 표현 계층(명령줄)이다. 흐름은 deploy/bluegreen.py, Docker 는 deploy/ops.py.

    python pipeline.py                       모든 단계(빠른 시험부터)
    python pipeline.py --skip-tests          시험과 비밀 값 찾기를 건너뛴다(실험에서 같은 코드를 여러 번 올릴 때)
    python pipeline.py --context <폴더> --suffix broken-ready   다른 소스 폴더로 이미지를 만든다(일부러 고장 낸 버전 실험)
    python pipeline.py --rollback            직전에 성공한 버전(previous_good 태그)을 같은 파랑-초록 순서로 다시 올린다.
                                             시험, 빌드, 마이그레이션은 하지 않는다(이미지는 태그로 남아 있다)

단계(앞 단계가 실패하면 뒤 단계로 가지 않는다)
1. 빠른 시험      python run_tests.py fast
2. 비밀 값 찾기   python secret_scan.py api/lab/s15_deploy (허용 아닌 것이 있으면 실패)
3. 이미지 만들기  books-api:<태그>, books-fakes:<태그>. 태그는 git 커밋 앞 7자리. 커밋하지 않은 변경이 있으면 -dirty 를 붙인다
4. 마이그레이션   docker compose run --rm migrate (한 번 돌고 끝나는 작업. 표 구조를 최신으로)
5. 배포           파랑-초록. 새 색을 띄우고 준비 확인, 스모크, 프록시 넘기기, 지켜보기(5xx 비율, p99)
6. 배포 뒤 확인   프록시를 거쳐 /health/ready 가 200 이고 버전이 새 태그인가
7. 되돌리기       5단계의 지켜보기나 6단계가 실패하면 이전 색으로 되돌린다(5단계 안에서 이미 했으면 결과만 적는다)
마지막 줄에 결과를 JSON 한 줄로 찍는다. 성공이면 종료 코드 0, 막힘·되돌림이면 1, 앞 단계 실패면 2.

GitHub Actions 예시(ci/github-actions.yml)는 1–3단계를 원격 실행기에서, 4–7단계를 배포 대상에서 돌리는 모양이다. 저장소 맨 위
.github/ 에 두지 않았다(두면 원격 저장소에 올리는 순간 실제로 돈다).
"""

import argparse
import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

from deploy import bluegreen
from deploy.ops import COLORS, DockerOps, State

HERE = Path(__file__).resolve().parent


def image_tag(context: Path = HERE, suffix: str = "") -> str:
    """git 커밋 앞 7자리. 이 폴더에 커밋하지 않은 변경이 있으면 -dirty(이미지가 그 커밋과 같지 않다는 표시). suffix 는 실험용 이름."""
    sha = subprocess.run(["git", "rev-parse", "--short=7", "HEAD"], cwd=HERE, capture_output=True, text=True, check=True).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain", "--", "."], cwd=HERE, capture_output=True, text=True, check=True).stdout.strip()
    tag = sha + ("-dirty" if dirty or context != HERE else "")
    return f"{tag}-{suffix}" if suffix else tag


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


def prepare(ops: DockerOps) -> State:
    """묶음의 바탕(비밀 값 파일, 프록시 설정, DB, 프록시)을 준비한다. 이미 있으면 그대로 둔다."""
    run([sys.executable, "deploy/make_secrets.py"])
    state = ops.load_state()
    if not ops.upstream_file.exists():
        ops.write_upstream(state.active or "blue")
    env = ops.env_for(state)
    ops.compose(env, "up", "-d", "db", "proxy")
    return state


def migrate(ops: DockerOps, tag: str) -> tuple[bool, str]:
    res = ops.migrate(ops.env_for(ops.load_state(), MIGRATE_TAG=tag))
    tail = (res.stdout + res.stderr).strip().splitlines()[-1:] if res.returncode else res.stdout.strip().splitlines()[-1:]
    return res.returncode == 0, " / ".join(tail)


def seed(ops: DockerOps, tag: str) -> None:
    """처음 한 번 예제 데이터를 넣는다(표를 비운다). 비밀번호는 이번 실행에서만 쓰는 무작위 값이고 어디에도 남기지 않는다."""
    env = {**ops.env_for(ops.load_state(), MIGRATE_TAG=tag), "BOOKS_SEED_PASSWORD": secrets.token_urlsafe(16)}
    ops.compose(env, "--profile", "ops", "run", "--rm", "-e", "BOOKS_SEED_PASSWORD", "migrate", "python", "setup_db.py", "--seed")


def update_worker(ops: DockerOps, tag: str) -> tuple[bool, str]:
    state = ops.load_state()
    previous = state.worker
    state.worker = tag
    env = ops.env_for(state)
    ops.up(env, ("smtp", "worker"))
    running = ops.container_state(env, "worker").startswith("running")
    if not running:  # 교차검토 반영: 전에는 작업자가 뜨지 않아도 성공으로 끝났다
        state.worker = previous
    ops.save_state(state)
    return running, f"worker, smtp → {tag}" if running else f"작업자가 떠 있지 않음: {ops.container_state(env, 'worker')}"


def after_check(ops: DockerOps, tag: str, timeout: float = 15) -> tuple[bool, str]:
    """프록시를 거쳐 새 버전이 답하는가(HTTPS, Caddy 의 CA 를 믿고)."""
    ops.fetch_root_cert(ops.env_for(ops.load_state()))
    deadline = time.monotonic() + timeout
    seen = None
    while time.monotonic() < deadline:
        seen = ops.proxy_version()
        if seen == tag:
            return True, f"프록시를 거친 응답의 버전 {seen}"
        time.sleep(0.5)
    return False, f"프록시를 거친 응답의 버전이 {seen}"


def roll_back_to(ops: DockerOps, color: str) -> tuple[bool, str]:
    """멈춰 둔 이전 색을 다시 띄우고 프록시를 돌린다(배포 뒤 확인이 실패했을 때)."""
    state = ops.load_state()
    env = ops.env_for(state)
    ops.compose(env, "--profile", color, "start", *COLORS[color])
    ok, _ = ops.wait_ready(COLORS[color], 40)
    if not ok:
        return False, f"{color} 가 준비되지 않아 되돌리지 못함"
    ops.switch(env, color)
    state.active = color
    ops.save_state(state)
    return True, f"{color}({state.tags.get(color)}) 로 되돌림"


def main() -> int:
    parser = argparse.ArgumentParser(description="15단계 배포 파이프라인")
    parser.add_argument("--skip-tests", action="store_true")
    parser.add_argument("--context", type=Path, default=HERE, help="이미지를 만들 소스 폴더(기본: 이 폴더)")
    parser.add_argument("--suffix", default="", help="태그 끝에 붙일 이름(실험용)")
    parser.add_argument("--watch", type=float, default=20.0, help="넘긴 뒤 지켜볼 초")
    parser.add_argument("--ready-timeout", type=float, default=40.0, help="새 색의 준비 확인을 기다릴 최대 초")
    parser.add_argument("--seed", action="store_true", help="처음 배포 때 예제 데이터를 넣는다(표를 비운다)")
    parser.add_argument("--rollback", action="store_true", help="직전에 성공한 버전으로 되돌린다")
    args = parser.parse_args()

    ops = DockerOps()
    lock = acquire_lock(ops)
    if lock is None:
        print(json.dumps({"outcome": "다른 배포가 진행 중(state/deploy.lock)", "stages": []}, ensure_ascii=False))
        return 2
    try:
        return run_pipeline(args, ops)
    finally:
        lock.unlink(missing_ok=True)


def acquire_lock(ops: DockerOps) -> Path | None:
    """배포 두 개가 동시에 같은 상태 파일과 프록시를 바꾸지 않게 한다. 파일을 새로 만들 수 있을 때만 잡는다.
    도구가 강제로 죽으면 잠금 파일이 남는다. 그때는 다른 배포가 없는지 확인하고 사람이 지운다."""
    ops.state_dir.mkdir(parents=True, exist_ok=True)
    lock = ops.state_dir / "deploy.lock"
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return None
    os.write(fd, str(os.getpid()).encode())
    os.close(fd)
    return lock


def run_pipeline(args, ops: DockerOps) -> int:
    if args.rollback:
        tag = ops.load_state().previous_good
        if not tag:
            print(json.dumps({"outcome": "되돌릴 버전이 없음", "stages": []}, ensure_ascii=False))
            return 2
    else:
        tag = image_tag(args.context.resolve(), args.suffix)
    if args.seed and (args.rollback or ops.load_state().last_good):
        # 교차검토 반영: 예제 데이터 넣기는 표를 비운다. 이미 배포한 묶음의 데이터를 지우지 않게 처음 배포에만 받는다
        print(json.dumps({"tag": tag, "outcome": "--seed 는 처음 배포에만 쓴다(표를 비운다)", "stages": []}, ensure_ascii=False))
        return 2
    stages: list[dict] = []
    result = {"tag": tag, "stages": stages}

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
        pass  # 이미 만든 이미지와 이미 올린 표 구조를 쓴다. 되돌리는 버전이 지금 표 구조를 받지 못하면 준비 확인에서 막힌다
    elif not args.skip_tests:
        if not stage("빠른 시험", lambda: run([sys.executable, "run_tests.py", "fast"])):
            return finish(2, "시험 실패")
        if not stage("비밀 값 찾기", lambda: run([sys.executable, "secret_scan.py", "api/lab/s15_deploy"])):
            return finish(2, "비밀 값 의심")
    if not args.rollback:
        if not stage("이미지 만들기", lambda: build(tag, args.context.resolve())):
            return finish(2, "빌드 실패")
        if not stage("묶음 준비", lambda: (prepare(ops), (True, "비밀 값 파일, DB, 프록시"))[1]):
            return finish(2, "준비 실패")
        if not stage("마이그레이션", lambda: migrate(ops, tag)):
            return finish(2, "마이그레이션 실패")
    if args.seed:
        stage("예제 데이터", lambda: (seed(ops, tag), (True, "표를 비우고 넣음"))[1])

    before_state = ops.load_state()
    previous = before_state.active
    good_before = (before_state.last_good, before_state.previous_good)
    report = None

    def do_deploy():
        nonlocal report
        report = bluegreen.deploy(tag, ops, bluegreen.Plan(ready_timeout=args.ready_timeout, watch_seconds=args.watch))
        result["deploy"] = {"outcome": report.outcome, "reason": report.reason, "color": report.color,
                            "rollback_seconds": report.rollback_seconds, "restored_seconds": report.restored_seconds,
                            "steps": [vars(s) for s in report.steps]}
        return report.ok, f"{report.outcome}: {report.reason}"
    if not stage("배포(파랑-초록)", do_deploy):
        if report is not None and report.outcome.startswith("되돌림"):
            stages.append({"name": "되돌리기", "ok": True, "seconds": report.rollback_seconds,
                           "detail": f"배포 단계 안에서 {previous} 로 되돌림. 프록시를 거친 응답이 이전 버전이 될 때까지 {report.restored_seconds}초"})
        return finish(1, report.outcome if report else "배포 실패")
    if not stage("배포 뒤 확인", lambda: after_check(ops, tag)):
        # 교차검토 반영: 배포 단계가 이미 이 태그를 성공으로 적었다. 되돌릴 대상이 이 태그가 되지 않게 성공 기록을 되돌린다
        state = ops.load_state()
        state.last_good, state.previous_good = good_before
        state.history.append({"tag": tag, "color": state.active, "outcome": "배포 뒤 확인 실패", "reason": stages[-1]["detail"]})
        ops.save_state(state)
        if previous:
            stage("되돌리기", lambda: roll_back_to(ops, previous))
        return finish(1, "배포 뒤 확인 실패")
    if not stage("작업자 바꾸기", lambda: update_worker(ops, tag)):
        return finish(1, "작업자 바꾸기 실패(서버는 새 버전)")
    return finish(0, "성공")


if __name__ == "__main__":
    sys.exit(main())
