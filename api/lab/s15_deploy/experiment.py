"""15단계 실험: 이미지 빌드, 파이프라인, 무중단 배포, 고장 난 버전 막기와 되돌리기, 백업과 복원. 결과는 results.txt.

    python experiment.py --reset  (s15_deploy 폴더에서. Docker 가 떠 있어야 한다. 약 6–8분)

이 컴퓨터의 Docker 에서만 돈다. 프로젝트 이름 books-prod 의 컨테이너와 볼륨(DB 포함), deploy/state(배포 상태와 백업 파일)를
처음에 지우고(down -v) 새로 만든다. 그래서 --reset 을 붙여야만 돈다(pipeline.py 로 띄워 둔 묶음을 모르고 지우지 않게).
다른 묶음(api-lab, db 폴더의 lab)은 건드리지 않는다. 끝나면 books-prod 를 내리고, 실험용으로 만든 이미지 태그를 지운다.

1. 이미지: 캐시 없이, 캐시 그대로, 코드 한 줄만 바꿔서 빌드 시간. 이미지 크기
2. 파이프라인 전체(빠른 시험 → 비밀 값 찾기 → 빌드 → 마이그레이션 → 예제 데이터 → 배포(배포 뒤 확인 포함)). 처음 배포
3. 무중단 배포: 요청을 계속 보내며 새 버전을 파랑-초록으로 올린다. 실패 수
3-2. 프록시 설정 다시 읽기만(서버는 그대로): 다시 읽은 시각을 적고, 다시 읽기가 없는 같은 길이의 기준 구간과 비교한다
4. 대조군: 같은 요청을 보내며 지금 서버 두 대를 한꺼번에 다시 만든다(멈췄다 켜기). 실패 수
5. 고장 난 버전 A(준비 확인 실패), B(시작하자마자 목록이 500), C(일부 책만 500, 스모크가 못 잡음)
6. 늦게 알아챈 되돌리기: 배포가 끝난 뒤 직전 버전(태그)을 파랑-초록으로 다시 올린다(pipeline.py --rollback)
7. 백업(pg_dump)과 다른 DB 로 복원, 되돌리기를 막는 마이그레이션 짧게 보기
8. 정상 종료: docker compose stop 이 SIGTERM 을 보낸 뒤 끝나기까지
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pipeline
from deploy import backup, bluegreen
from deploy.ops import COLORS, PROXY_URL, ROOT_CERT, DockerOps
from deploy.traffic import Traffic

HERE = Path(__file__).resolve().parent
OUT = HERE / "results.txt"
lines: list[str] = []


def say(text: str = "") -> None:
    print(text, flush=True)
    lines.append(text)


def sh(cmd: list[str], cwd: Path = HERE, check: bool = True, timeout: float = 1800) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=check,
                          timeout=timeout, env={**os.environ, "PYTHONIOENCODING": "utf-8", "MSYS_NO_PATHCONV": "1"})


def image_size(ref: str) -> int:
    return int(sh(["docker", "image", "inspect", ref, "--format", "{{.Size}}"]).stdout.strip())


def disk_size(ref: str) -> str:
    repo, _, tag = ref.partition(":")
    out = sh(["docker", "images", "--format", "{{.Tag}} {{.Size}}", repo]).stdout.split("\n")
    return next((line.split(" ", 1)[1] for line in out if line.split(" ", 1)[0] == tag), "?")


def timed_build(tag: str, context: Path, no_cache: bool = False) -> float:
    started = time.perf_counter()
    extra = ["--no-cache"] if no_cache else []
    sh(["docker", "build", "-q", *extra, "-t", f"books-api:{tag}", "--build-arg", f"APP_VERSION={tag}", "."], context)
    return time.perf_counter() - started


def source_copy(root: Path, name: str, patches: list[tuple[str, str, str]] = ()) -> Path:
    """빌드에 쓰는 파일만 복사해 고친다(원본 폴더는 건드리지 않는다). patches: (파일, 바꿀 글, 새 글)."""
    target = root / name
    ignore = shutil.ignore_patterns("__pycache__", "state", "secrets", "results.txt", "*.pyc")
    shutil.copytree(HERE, target, ignore=ignore)
    for rel, old, new in patches:
        path = target / rel
        text = path.read_text(encoding="utf-8")
        if text.count(old) != 1:
            raise SystemExit(f"{rel} 에서 바꿀 곳을 하나로 찾지 못했다: {old[:40]}")
        path.write_text(text.replace(old, new), encoding="utf-8", newline="\n")
    return target


def run_pipeline(*args: str) -> dict:
    res = sh([sys.executable, "pipeline.py", *args], check=False, timeout=1800)
    last = [line for line in res.stdout.splitlines() if line.startswith("{")]
    if not last:
        raise SystemExit(f"파이프라인 결과 줄이 없다: {res.stdout[-800:]} {res.stderr[-800:]}")
    result = json.loads(last[-1])
    result["exit"] = res.returncode
    return result


def with_traffic(fn, before: float = 3.0, after: float = 3.0):
    traffic = Traffic(PROXY_URL, str(ROOT_CERT)).start()
    time.sleep(before)
    started = traffic.now()
    value = fn()
    ended = traffic.now()
    time.sleep(after)
    return value, traffic.stop(), (started, ended)


def stage_line(result: dict) -> str:
    return ", ".join(f"{s['name']} {s['seconds']}초{'' if s['ok'] else '(실패)'}" for s in result["stages"])


def deploy_steps(result: dict) -> str:
    d = result.get("deploy") or {}
    return ", ".join(f"{s['name']} {s['seconds']}초{'' if s['ok'] else '(실패)'}" for s in d.get("steps", []))


def main() -> None:
    ops = DockerOps()
    env0 = ops.env_for(ops.load_state())
    say("15단계 실험 결과 (python experiment.py)")
    say(f"Docker {sh(['docker', 'version', '--format', '{{.Server.Version}}']).stdout.strip()}, "
        f"Compose {sh(['docker', 'compose', 'version', '--short']).stdout.strip()}, Python {sys.version.split()[0]}")
    say("모든 요청은 이 컴퓨터 안(127.0.0.1)에서 오간다. 시간은 이 컴퓨터 한 대에서 한 번 잰 값이다")
    head = sh(["git", "rev-parse", "--short=7", "HEAD"]).stdout.strip()
    dirty = bool(sh(["git", "status", "--porcelain", "--", "."]).stdout.strip())
    say(f"실행 {time.strftime('%Y-%m-%d %H:%M')}, 명령 python experiment.py {' '.join(sys.argv[1:])}")
    say(f"소스: 기준 커밋 {head}, 이 폴더에 커밋하지 않은 변경 "
        f"{'있음(내용 해시 ' + pipeline.content_hash(HERE) + ', 배포 태그에 -dirty-<해시>)' if dirty else '없음'}")
    digests = []
    for ref in ("python:3.14-slim", "postgres:17.12", "caddy:2.10-alpine"):
        out = sh(["docker", "image", "inspect", ref, "--format", "{{index .RepoDigests 0}}"], check=False).stdout.strip()
        digests.append(f"{ref} {out.split('@')[-1][:19] if out else '없음'}")
    say("바탕 이미지(이 컴퓨터에 받아 둔 것의 digest 앞부분): " + ", ".join(digests))
    ops.compose(env0, "--profile", "blue", "--profile", "green", "--profile", "worker", "--profile", "ops", "down", "-v",
                check=False)
    shutil.rmtree(ops.state_dir, ignore_errors=True)
    scratch = Path(tempfile.mkdtemp(prefix="s15-exp-"))
    made_tags: list[str] = []
    try:
        # 1. 이미지
        say()
        say("[1] 이미지 빌드 시간과 크기 (빌드 위치 s15_deploy, 서버 이미지 runtime 단계만)")
        base = "exp-build"
        t_nocache = timed_build(base, HERE, no_cache=True)
        t_cached = timed_build(base, HERE)
        changed = source_copy(scratch, "changed", [("layered/health.py", '"""15단계: 상태 확인 주소와 기본 지표.',
                                                     '"""15단계(빌드 캐시 실험으로 한 줄 바꿈): 상태 확인 주소와 기본 지표.')])
        t_changed = timed_build(base + "-changed", changed)
        made_tags += [base, base + "-changed"]
        say(f"- 캐시 없이(--no-cache): {t_nocache:.1f}초")
        say(f"- 바뀐 것 없이 다시: {t_cached:.1f}초 (모든 층을 캐시에서 씀)")
        say(f"- 코드 한 줄만 바꾸고 다시: {t_changed:.1f}초 (패키지 설치 층은 캐시, 코드 복사부터 다시)")
        say(f"- 크기(압축해 내려받는 크기, docker image inspect 의 Size): 바탕 python:3.14-slim "
            f"{image_size('python:3.14-slim') / 1e6:.0f}MB, 서버 이미지 {image_size('books-api:' + base) / 1e6:.0f}MB")
        say(f"- 크기(풀어 놓은 디스크 크기, docker images 의 SIZE): 바탕 {disk_size('python:3.14-slim')}, "
            f"서버 이미지 {disk_size('books-api:' + base)}")
        user = sh(["docker", "run", "--rm", f"books-api:{base}", "id", "-u"]).stdout.strip()
        say(f"- 서버 이미지 안의 사용자 번호: {user} (root 는 0)")

        # 2. 파이프라인 전체
        say()
        say("[2] 파이프라인 전체 (python pipeline.py --seed). 처음 배포라 되돌릴 이전 색이 없다")
        first = run_pipeline("--seed", "--watch", "5")
        made_tags.append(first["tag"])
        say(f"- 결과: {first['outcome']} (종료 코드 {first['exit']}), 태그 {first['tag']}")
        say(f"- 단계별 시간: {stage_line(first)}")
        prep = next((x for x in first["stages"] if x["name"] == "묶음 준비"), {})
        say(f"- 묶음 준비: {prep.get('detail', '')}")
        if first["exit"] != 0:
            raise SystemExit("처음 배포가 실패해 뒤 실험을 하지 않는다")
        ok, detail = pipeline.seed(ops, first["tag"])
        say(f"- 데이터가 들어간 뒤 예제 데이터를 다시 넣으려 하면: {'넣음' if ok else '거절'}. {detail}")
        ops.fetch_root_cert(ops.env_for(ops.load_state()))

        # 3. 무중단 배포
        say()
        say("[3] 무중단 배포: 프록시로 초당 약 40개 요청을 보내며 새 버전을 파랑-초록으로 올린다 (--skip-tests)")
        result, summary, (s, e) = with_traffic(lambda: run_pipeline("--skip-tests", "--suffix", "v2", "--watch", "15"))
        made_tags.append(result["tag"])
        say(f"- 배포 결과: {result['outcome']}. 배포 단계: {deploy_steps(result)}")
        say(f"- 요청: {summary.line()}")
        say(f"- 상태 코드별: {summary.by_status}")
        say(f"- 버전이 바뀐 때(요청 시작 뒤 초): {[(round(t, 2), v) for t, v in summary.versions]}, 배포 실행 구간 {s:.2f}–{e:.2f}초")

        # 3-2. 넘기기(caddy reload) 자체가 연결을 끊는가: 서버는 그대로 두고 목록 순서만 바꿔 20번 다시 읽힌다
        say()
        say("[3-2] 프록시 설정 다시 읽기만: 같은 서버 두 대의 순서만 바꿔 caddy reload 를 20번 (요청을 계속 보내며).")
        say("      이어서 다시 읽기 없이 같은 길이로 요청만 보낸 기준 구간을 잰다")
        state = ops.load_state()
        env = ops.env_for(state)
        names = list(COLORS[state.active])
        traffic = Traffic(PROXY_URL, str(ROOT_CERT)).start()
        time.sleep(2)
        reloads: list[tuple[float, float]] = []
        for i in range(20):
            order = names if i % 2 else names[::-1]
            ops.upstream_file.write_text("to " + " ".join(f"{n}:8000" for n in order) + "\n", encoding="utf-8", newline="\n")
            r0 = traffic.now()
            ops.compose(env, "exec", "-T", "proxy", "caddy", "reload", "--config", "/etc/caddy/Caddyfile",
                        "--adapter", "caddyfile", timeout=60)
            reloads.append((r0, traffic.now()))
            time.sleep(1.0)
        span = traffic.now()
        summary = traffic.stop()
        ops.write_upstream(state.active)
        failed = [x for x in traffic.samples if x.status is None or x.status >= 500]
        near = [x for x in failed if any(a - 0.5 <= x.at <= b + 1.0 for a, b in reloads)]
        baseline = Traffic(PROXY_URL, str(ROOT_CERT)).start()
        time.sleep(span)
        base_summary = baseline.stop()
        say(f"- 다시 읽기 구간({span:.1f}초): {summary.line()}")
        say(f"- 다시 읽기 구간의 상태 코드별: {summary.by_status}")
        say(f"- 기준 구간(다시 읽기 없음, {span:.1f}초): {base_summary.line()}")
        say(f"- 다시 읽기 명령 20번의 시각(요청 시작 뒤 초, 명령 시작–끝): {[(round(a, 1), round(b, 1)) for a, b in reloads]}")
        say(f"- 다시 읽기 구간의 실패 {len(failed)}개 가운데 명령 구간(시작 0.5초 전부터 끝 1초 뒤까지) 안에 든 것: {len(near)}개")

        # 4. 대조군
        say()
        say("[4] 대조군: 같은 요청을 보내며 지금 서버 두 대를 한꺼번에 다시 만든다(docker compose up --force-recreate)")
        state = ops.load_state()

        def recreate():
            started = time.perf_counter()
            ops.up(ops.env_for(state), COLORS[state.active])
            ok, _ = ops.wait_ready(COLORS[state.active], 60)
            return ok, time.perf_counter() - started
        (ok, took), summary, (s, e) = with_traffic(recreate)
        say(f"- 다시 만들고 준비될 때까지 {took:.1f}초 (준비됨 {ok})")
        say(f"- 요청: {summary.line()}")
        say(f"- 상태 코드별: {summary.by_status}")

        # 5. 고장 난 버전
        broken = {
            "broken-ready": ("A 준비 확인 실패: 새 코드가 아직 없는 마이그레이션 0011 을 기대한다",
                             [("layered/pg_repo.py", 'REQUIRED_REVISION = "0010"', 'REQUIRED_REVISION = "0011"')],
                             ["--ready-timeout", "20"]),
            "broken-500": ("B 시작하자마자 500: 책 목록이 늘 예외",
                           [("layered/services.py", '        """커서 방식. cursor 가 없으면 첫 페이지, 있으면 그 커서가 가리키는 위치 다음부터."""\n',
                             '        """커서 방식. cursor 가 없으면 첫 페이지, 있으면 그 커서가 가리키는 위치 다음부터."""\n'
                             '        raise RuntimeError("실험용 고장: 목록")\n')], []),
            "broken-some": ("C 일부만 500: 짝수 번호 책을 읽으면 예외(스모크는 1번 책만 본다)",
                            [("layered/services.py", "    def get_book(self, book_id: int) -> Book:\n",
                              "    def get_book(self, book_id: int) -> Book:\n"
                              "        if book_id % 2 == 0:\n            raise RuntimeError(\"실험용 고장: 짝수 번호\")\n")], []),
        }
        say()
        say("[5] 고장 난 버전을 같은 파이프라인으로 올린다(요청을 계속 보내며). 지켜보기 20초, 기준: 5xx 비율 1% 또는 p99 1초, 최소 20개")
        for suffix, (title, patches, extra) in broken.items():
            context = source_copy(scratch, suffix, patches)
            before_state = ops.load_state()
            result, summary, (s, e) = with_traffic(
                lambda: run_pipeline("--skip-tests", "--context", str(context), "--suffix", suffix, "--watch", "20", *extra))
            made_tags.append(result["tag"])
            after_state = ops.load_state()
            d = result.get("deploy") or {}
            say(f"- {title}")
            say(f"  결과: {result['outcome']} (종료 코드 {result['exit']}). 이유: {d.get('reason', '')}")
            if d.get("warnings"):
                say(f"  경고: {d['warnings']}")
            say(f"  배포 단계: {deploy_steps(result)}")
            if d.get("rollback_seconds") is not None:
                say(f"  되돌리기: 판단 뒤 프록시를 바꾸기까지 {d['rollback_seconds']}초, 프록시를 거친 응답이 이전 버전이 될 때까지 "
                    f"{d['restored_seconds']}초")
            say(f"  지금 색: {before_state.active} → {after_state.active} (태그 {after_state.tags.get(after_state.active)})")
            say(f"  요청: {summary.line()}")
            say(f"  상태 코드별: {summary.by_status}")

        # 6. 늦게 알아챈 되돌리기
        say()
        say("[6] 늦게 알아챈 되돌리기: 배포가 끝나 이전 색을 멈춘 뒤, 직전 버전(태그)을 다시 올린다 (pipeline.py --rollback, 지켜보기 5초)")
        state = ops.load_state()
        say(f"- 지금 {state.last_good}, 되돌릴 버전 {state.previous_good}")
        result, summary, (s, e) = with_traffic(lambda: run_pipeline("--rollback", "--watch", "5"))
        say(f"- 결과: {result['outcome']}, 명령 전체 {e - s:.1f}초. 배포 단계: {deploy_steps(result)}")
        say(f"- 요청: {summary.line()}")
        say(f"- 상태 코드별: {summary.by_status}")
        say(f"- 버전이 바뀐 때(요청 시작 뒤 초): {[(round(t, 2), v) for t, v in summary.versions]}")
        say(f"- 단계별 시간: {stage_line(result)}")

        # 7. 백업과 복원
        say()
        say("[7] 백업과 복원 (DB 컨테이너 안에서 pg_dump -Fc, 다른 DB library_restore 로 pg_restore -j 2)")
        env = ops.env_for(ops.load_state())
        backup.psql(ops, env, "library",
                    "INSERT INTO books (title, author, isbn, copies) "
                    "SELECT '백업 실험 책 ' || g, '실험', 'exp-' || g, 1 FROM generate_series(1, 200000) g")
        size = backup.db_size(ops, env, "library")
        counts = backup.table_counts(ops, env, "library")
        say(f"- 데이터: 책 {counts['books']:,}권(실험용 200,000권 포함), DB 크기 {size / 1e6:.1f}MB")
        d = backup.dump(ops, env)
        say(f"- 백업: {d.seconds:.2f}초, 파일 {d.size / 1e6:.1f}MB. 검증 값(백업 직전과 직후의 행 수가 같을 때만 적는다): "
            f"{'적음' if d.expected else '못 적음'}")
        backup.psql(ops, env, "library",
                    "INSERT INTO books (title, author, isbn, copies) VALUES ('백업 뒤 쓰기', '실험', 'exp-after', 1)")
        r = backup.restore(ops, env, d.path)
        say(f"- 복원(백업 뒤 지금 DB 에 책 1권을 더 넣은 다음): {r.seconds:.2f}초, 확인 {'통과' if r.ok else '실패'}. {r.detail}")
        meta = d.path.with_suffix(".json")
        good = meta.read_text(encoding="utf-8")
        broken = json.loads(good)
        broken["expected"]["counts"]["books"] += 1
        meta.write_text(json.dumps(broken), encoding="utf-8")
        r2 = backup.restore(ops, env, d.path)
        meta.write_text(good, encoding="utf-8")
        kept = backup.table_counts(ops, env, "library_restore")
        say(f"- 검증 값과 맞지 않는 복원(검증 값의 책 수를 1 늘려 둠): 확인 {'통과' if r2.ok else '실패'}. {r2.detail}. "
            f"앞에서 복원해 둔 library_restore 의 책은 {kept['books']:,}권")

        say()
        say("[7-2] 되돌리기를 막는 마이그레이션(짧게): 복원한 DB 에 '책 제목 열 이름 바꾸기'를 0011 로 적용하고, 지금 이미지를 붙인다")
        backup.psql(ops, env, "library_restore",
                    "ALTER TABLE books RENAME COLUMN title TO name; UPDATE alembic_version SET version_num = '0011'")
        probe = (
            "import os, sys\n"
            "url = open(os.environ.pop('BOOKS_DATABASE_URL_FILE')).read().strip().rsplit('/', 1)[0] + '/library_restore'\n"
            "os.environ['BOOKS_DATABASE_URL'] = url\n"
            "from layered.pg_repo import PgRepository\n"
            "from layered.ports import StorageNotReady\n"
            "repo = PgRepository(pool_size=1, pool_timeout=3)\n"
            "try:\n    repo.check_ready(2); print('준비 확인: 200')\n"
            "except StorageNotReady as e:\n    print('준비 확인: 503,', str(e).split('.')[0])\n"
            "try:\n    with repo.transaction():\n        repo.get_book(1)\n    print('옛 코드로 책 읽기: 성공')\n"
            "except Exception as e:\n    print('옛 코드로 책 읽기:', type(e).__name__)\n"
            "repo.close()\n")
        out = ops.compose(ops.env_for(ops.load_state(), MIGRATE_TAG=ops.load_state().tags[ops.load_state().active]),
                          "--profile", "ops", "run", "--rm", "migrate", "python", "-c", probe, check=False)
        for line in out.stdout.strip().splitlines():
            say(f"- {line}")

        say()
        say("[8] 정상 종료: docker compose stop 이 SIGTERM 을 보낸 뒤 끝나기까지 (기다림 상한: 서버 25초, 작업자 15초, 그 밖 10초)")
        env = ops.env_for(ops.load_state())
        for service in (*COLORS[ops.load_state().active], "worker", "smtp"):
            started = time.perf_counter()
            ops.stop(env, (service,))
            took = time.perf_counter() - started
            say(f"- {service}: {took:.1f}초, 상태 {ops.container_state(env, service)}")
    finally:
        env = ops.env_for(ops.load_state())
        ops.compose(env, "--profile", "blue", "--profile", "green", "--profile", "worker", "--profile", "ops", "down", "-v",
                    check=False)
        for tag in set(made_tags):
            sh(["docker", "rmi", f"books-api:{tag}"], check=False)
            sh(["docker", "rmi", f"books-fakes:{tag}"], check=False)
        shutil.rmtree(scratch, ignore_errors=True)
        OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
        say()
        say(f"결과를 {OUT.name} 에 적었다. books-prod 묶음은 내렸다(down -v)")


if __name__ == "__main__":
    if "--reset" not in sys.argv[1:]:
        print("books-prod 묶음의 DB 볼륨과 deploy/state(백업 포함)를 지우고 시작한다. 그래도 되면 --reset 을 붙여 다시 실행한다.")
        sys.exit(2)
    main()
