"""6단계 실험: 비밀번호 저장 방식, 서버 세션 대 JWT, 남의 자원에 403 대 404, 로그인 응답 시간.

실험 1. 비밀번호 저장 방식: 해시 1회 시간(예열 뒤 반복, 최솟값, 중앙값, 최댓값)과 같은 비밀번호가 같은 값이 되는지
실험 2. 인증 방식(session, jwt, jwt_denylist): 로그아웃과 계정 정지 뒤 기존 토큰이 통하는지, 만료 뒤에는 어떤지
실험 3. 요청 하나를 인증할 때 DB에 보내는 SQL 문장 수와 걸린 시간, 차단 목록 행 수에 따른 조회 시간
실험 4. 남의 대여 기록을 물었을 때 404(숨김)와 403(권한 없음)의 응답 비교
실험 5. 로그인 실패 응답 시간: 없는 이메일과 틀린 비밀번호(가짜 해시 확인을 켰을 때와 껐을 때)
실행 순서는 1, 5, 2, 3, 4 다(실험 5를 앞에 둔 이유는 main_ 의 주석).

범위: 한 대의 개발용 PC, PostgreSQL 17(Docker, api-lab, 5470번 포트, 시험 전용 DB library_s06_test).
HTTP 요청은 FastAPI TestClient 로 같은 프로세스 안에서 보낸다(네트워크와 uvicorn 은 거치지 않는다).
실험 2–4 의 예제 회원 비밀번호 해시는 값싼 시험용 설정(auth_fixtures.CHEAP_HASHER)이다. 이 세 실험은 해시 시간을 재지 않는다.
실험 2 표의 "막힘(401)"은 응용 계층이 낸 예외(Unauthenticated)를 HTTP 상태 코드로 옮겨 적은 것이다.
시간은 PC 상태에 따라 흔들리므로 숫자 자체보다 방식 사이의 크기 차이(몇 배인가)를 본다.

실행 (s06_auth 폴더에서, api-lab PostgreSQL 을 띄운 뒤):
    python experiment.py --out results.txt
--out 을 빼면 화면에만 찍는다. 결과 파일은 UTF-8 로 직접 저장한다.
"""

import argparse
import logging
import platform
import statistics
import sys
import time
from datetime import datetime

import argon2
from importlib.metadata import version

import pg_support  # 시험 전용 DB로 주소를 바꾼다(아래 저장소보다 먼저 불러야 한다)
from auth_fixtures import MEMBER1, MEMBER2, SEED_PASSWORD, bearer, make_client, make_services
from layered import main
from layered.auth_service import AuthService
from layered.domain import Principal, Unauthenticated, AccountSuspended
from layered.passwords import Argon2Hasher, PlainHasher, SaltedSha256Hasher, Sha256Hasher
from layered.pg_repo import PgRepository

OUT: list[str] = []
ALICE = Principal(1, "member")  # 예제 회원 1번(MEMBER1)


def say(line: str = "") -> None:
    print(line)
    OUT.append(line)


def timed(fn, warmup: int, repeat: int, batch: int = 1) -> list[float]:
    """fn 을 warmup 번 먼저 돌리고(결과 버림), repeat 번 잰 시간(밀리초) 목록을 돌려준다.

    batch 가 1보다 크면 한 표본마다 fn 을 batch 번 연달아 돌리고 batch 로 나눈다. Windows 의 시계(perf_counter)는
    0.1 마이크로초 단위라, SHA-256 한 번(1 마이크로초 안쪽)처럼 짧은 일은 한 번씩 재면 시계 단위에 묻힌다."""
    for _ in range(warmup):
        fn()
    samples = []
    for _ in range(repeat):
        start = time.perf_counter()
        for _ in range(batch):
            fn()
        samples.append((time.perf_counter() - start) * 1000 / batch)
    return samples


def summary(samples: list[float]) -> str:
    s = sorted(samples)
    p95 = s[min(len(s) - 1, int(len(s) * 0.95))]
    # 유효숫자 4자리로 찍는다. 0.0007 ms 처럼 아주 짧은 값도 자릿수가 사라지지 않게 하려는 것이다
    return (f"최소 {s[0]:.4g} / 중앙값 {statistics.median(s):.4g} / 95번째 백분위 {p95:.4g} / "
            f"최대 {s[-1]:.4g} ms (n={len(s)})")


# --- 실험 1 ---
def exp_hashing() -> None:
    say("## 실험 1. 비밀번호 저장 방식")
    default = argon2.PasswordHasher()
    say(f"argon2-cffi {version("argon2-cffi")} 기본값: type={default.type.name}, time_cost={default.time_cost}, "
        f"memory_cost={default.memory_cost}KiB, parallelism={default.parallelism}, "
        f"hash_len={default.hash_len}, salt_len={default.salt_len}")
    password = SEED_PASSWORD
    owasp_min = {"time_cost": 2, "memory_cost": 19 * 1024, "parallelism": 1}
    # (이름, 해시 도구, 예열 횟수, 표본 수, 표본 하나에 연달아 돌리는 횟수)
    cases = [
        ("평문", PlainHasher(), 1000, 200, 1000),
        ("SHA-256 한 번", Sha256Hasher(), 1000, 200, 1000),
        ("소금 + SHA-256 한 번", SaltedSha256Hasher(), 1000, 200, 1000),
        ("argon2id (OWASP 최소 설정 m=19MiB, t=2, p=1)", Argon2Hasher(**owasp_min), 3, 30, 1),
        ("argon2id (argon2-cffi 기본값 m=64MiB, t=3, p=4)", Argon2Hasher(), 3, 30, 1),
    ]
    say("| 방식 | 해시 1회 시간 | 같은 비밀번호 두 번 → 같은 값? | 저장값 앞부분 |")
    say("|---|---|---|---|")
    say("평문과 SHA-256 계열은 표본 하나에 1000번 연달아 돌려 나눈 값이다(시계 단위보다 짧아서). argon2id 는 한 번씩 쟀다.")
    for name, hasher, warmup, repeat, batch in cases:
        samples = timed(lambda: hasher.hash(password), warmup, repeat, batch)
        same = hasher.hash(password) == hasher.hash(password)
        stored = hasher.hash(password)
        shown = "(비밀번호 원문)" if stored == password else stored[:32] + "…"
        say(f"| {name} | {summary(samples)} | {'예' if same else '아니오'} | `{shown}` |")
    say()
    say("참고: 한 코어가 1초에 시도할 수 있는 추측 횟수는 대략 1000 ÷ 중앙값(ms)이다. 공격자는 GPU 와 여러 코어를 쓰므로")
    say("실제 공격 속도는 이 값보다 훨씬 빠를 수 있다. 여기서 볼 것은 방식 사이의 배수 차이다.")
    say()


# --- 실험 2 ---
def statuses(auth: AuthService, token: str) -> str:
    try:
        auth.authenticate(token)
        return "통함"
    except Unauthenticated:
        return "막힘(401)"
    except AccountSuspended:
        return "막힘(403)"


def refresh_status(auth: AuthService, refresh: str | None) -> str:
    if refresh is None:
        return "해당 없음"
    try:
        auth.refresh(refresh)
        return "새 토큰 받음"
    except (Unauthenticated, AccountSuspended):
        return "거절"


def exp_revocation(repo: PgRepository, seed: dict) -> None:
    say("## 실험 2. 로그아웃과 계정 정지 뒤 기존 토큰")
    ttl = 2
    say(f"접근 토큰 수명 {ttl}초(JWT exp 는 초 단위로 버림하므로 실제 수명은 1초 초과 {ttl}초 이하), 세션 수명 8시간.")
    say("| 방식 | 로그아웃 직후 그 토큰 | 정지 직후 기존 토큰 | 정지 직후 새로 고침 | 정지 뒤 수명 지나서 기존 토큰 |")
    say("|---|---|---|---|---|")
    admin = Principal(3, "admin")
    for mode in ("session", "jwt", "jwt_denylist"):
        repo.reset(seed)
        auth = make_services(repo, mode=mode, access_ttl=ttl).auth
        first = auth.login(MEMBER1, SEED_PASSWORD)
        auth.logout(ALICE, first["access_token"], first.get("refresh_token"))
        after_logout = statuses(auth, first["access_token"])
        second = auth.login(MEMBER1, SEED_PASSWORD)
        auth.suspend(admin, 1)
        after_suspend = statuses(auth, second["access_token"])
        refreshed = refresh_status(auth, second.get("refresh_token"))
        time.sleep(ttl + 0.1)
        after_expiry = statuses(auth, second["access_token"])
        say(f"| {mode} | {after_logout} | {after_suspend} | {refreshed} | {after_expiry} |")
    say()


# --- 실험 3 ---
def exp_lookups(repo: PgRepository, seed: dict) -> None:
    say("## 실험 3. 요청 하나를 인증할 때의 DB 조회")
    say("SQL 문장 수는 저장소가 보낸 문장만 센다(BEGIN, COMMIT 은 세지 않는다).")
    say("시간은 authenticate() 한 번(토큰 확인부터 회원 정보 얻기까지). 예열 50번 뒤 1000번 잼.")
    say("| 방식 | authenticate() 한 번의 SQL 문장 수 | GET /me 한 번의 SQL 문장 수 | authenticate() 시간 |")
    say("|---|---|---|---|")
    for mode in ("session", "jwt", "jwt_denylist"):
        services = make_services(repo, mode=mode)
        client = make_client(services)  # 안에서 /_debug/reset 으로 예제 데이터를 넣는다
        auth = services.auth
        token = auth.login(MEMBER1, SEED_PASSWORD)["access_token"]
        before = repo.query_count
        auth.authenticate(token)
        per_auth = repo.query_count - before
        before = repo.query_count
        assert client.get("/me", headers=bearer(token)).status_code == 200
        per_me = repo.query_count - before
        samples = timed(lambda: auth.authenticate(token), 50, 1000)
        say(f"| {mode} | {per_auth} | {per_me} | {summary(samples)} |")
        main.set_services(None)
    say()

    say("차단 목록 행 수에 따른 jwt_denylist 의 authenticate() 시간(차단 목록은 jti 기본 키 색인으로 찾는다).")
    say("| 차단 목록 행 수 | authenticate() 시간 |")
    say("|---|---|")
    repo.reset(seed)
    auth = make_services(repo, mode="jwt_denylist").auth
    token = auth.login(MEMBER1, SEED_PASSWORD)["access_token"]
    for rows in (0, 10_000, 100_000):
        with repo.transaction():
            repo._q("TRUNCATE token_denylist")
            if rows:
                repo._q("INSERT INTO token_denylist (jti, expires_at) "
                        "SELECT md5(g::text), now() + interval '15 minutes' FROM generate_series(1, %s) g", (rows,))
        with repo.transaction():
            repo._q("ANALYZE token_denylist")
        say(f"| {rows:,} | {summary(timed(lambda: auth.authenticate(token), 50, 1000))} |")
    say()


# --- 실험 4 ---
def exp_foreign(repo: PgRepository) -> None:
    say("## 실험 4. 남의 대여 기록을 물었을 때 404 와 403")
    say("회원 1번이 빌린 기록을 회원 2번이 조회한다. 비교 대상은 같은 회원 2번이 없는 번호(999)를 조회한 응답이다.")
    say("| 설정 | 남의 기록 | 없는 번호 | 두 응답을 구별할 수 있나 |")
    say("|---|---|---|---|")
    for hide in (True, False):
        client = make_client(make_services(repo, mode="session", hide_foreign=hide))
        alice = bearer(client.post("/auth/login", json={"email": MEMBER1, "password": SEED_PASSWORD}).json()["access_token"])
        bob = bearer(client.post("/auth/login", json={"email": MEMBER2, "password": SEED_PASSWORD}).json()["access_token"])
        client.cookies.clear()
        rid = client.post("/rentals", json={"book_id": 1}, headers=alice).json()["id"]
        foreign = client.get(f"/rentals/{rid}", headers=bob)
        unknown = client.get("/rentals/999", headers=bob)
        fb, ub = foreign.json(), unknown.json()
        same = (foreign.status_code == unknown.status_code and fb["type"] == ub["type"]
                and fb["title"] == ub["title"])
        name = "숨김(BOOKS_HIDE_FOREIGN=1, 기본)" if hide else "권한 없음(BOOKS_HIDE_FOREIGN=0)"
        say(f"| {name} | {foreign.status_code} {fb['title']} | {unknown.status_code} {ub['title']} | "
            f"{'구별 못 함(상태 코드, type, title 같음)' if same else '구별함 → 그 번호의 기록이 있다는 것이 드러남'} |")
        main.set_services(None)
    say()


# --- 실험 5 ---
def exp_login_timing(repo: PgRepository) -> None:
    say("## 실험 5. 로그인 실패 응답 시간(서버 기본 argon2 설정)")
    say("login() 한 번의 시간. 예열 3번 뒤 30번 잼. 없는 이메일과 틀린 비밀번호를 번갈아 재어 PC 상태 변화가 양쪽에 고르게 가게 했다.")
    say("같은 프로세스 안의 함수 호출이며 HTTP 는 거치지 않는다. 기준으로 같은 자리에서 argon2 확인(verify) 한 번만의 시간도 잰다.")
    hasher = Argon2Hasher()
    stored = hasher.hash(SEED_PASSWORD)
    repo.reset({MEMBER1: stored})
    baseline = timed(lambda: hasher.verify(stored, SEED_PASSWORD + "x"), 3, 30)
    say(f"기준: argon2 확인 한 번 {summary(baseline)}")
    say("| 가짜 해시 확인 | 없는 이메일 | 틀린 비밀번호 |")
    say("|---|---|---|")
    for equalize in (True, False):
        auth = AuthService(repo, hasher, mode="session", equalize_timing=equalize)

        def attempt(email):
            def run():
                try:
                    auth.login(email, SEED_PASSWORD + "x")
                except Unauthenticated:
                    pass
            return run

        unknown_run, wrong_run = attempt("nobody@example.com"), attempt(MEMBER1)
        for _ in range(3):
            unknown_run(); wrong_run()
        unknown, wrong = [], []
        for _ in range(30):
            unknown += timed(unknown_run, 0, 1)
            wrong += timed(wrong_run, 0, 1)
        say(f"| {'켬(기본)' if equalize else '끔'} | {summary(unknown)} | {summary(wrong)} |")
    say()
    say("주의: login() 시간이 기준(확인 한 번)보다 크다. login() 은 DB 조회(응답을 기다리는 동안 CPU 를 쉼)를 포함하는데,")
    say("이 PC 에서는 프로세스가 쉬었다가 다시 계산하면 argon2 가 느려지는 현상을 봤다(원인은 모름). 그래서 표의 숫자는")
    say("같은 조건으로 잰 두 열(없는 이메일, 틀린 비밀번호)끼리만 비교한다.")
    say()


def main_() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", help="결과를 UTF-8 로 저장할 파일 경로")
    args = parser.parse_args()
    if not pg_support.PG_AVAILABLE:
        sys.exit("PostgreSQL(api-lab, 5470번 포트)이 떠 있지 않다. docker compose -p api-lab -f ../docker-compose.yml up -d")
    logging.getLogger("s04_problems").disabled = True

    say(f"# 6단계 실험 결과 ({datetime.now().strftime('%Y-%m-%d %H:%M')})")
    say(f"파이썬 {platform.python_version()}, {platform.system()} {platform.release()}, "
        f"argon2-cffi {version("argon2-cffi")}, PyJWT {version("PyJWT")}")
    say()
    exp_hashing()

    pg_support.migrate("head", clear_first=True)
    repo = PgRepository(pool_size=4)
    try:
        from auth_fixtures import CHEAP_HASHER
        from layered.pg_repo import INITIAL_MEMBERS
        seed = {email: CHEAP_HASHER.hash(SEED_PASSWORD) for _, _, email, _ in INITIAL_MEMBERS}
        # 실험 5(argon2 시간)를 실험 2보다 먼저 돌린다. 실험 2는 토큰 만료를 기다리느라 몇 초 쉬는데,
        # 이 PC(Windows 11)에서는 프로세스가 몇 초 쉰 뒤 argon2 시간이 3배 넘게 늘고 돌아오지 않았다(직접 확인, 원인은 모름)
        exp_login_timing(repo)
        exp_revocation(repo, seed)
        exp_lookups(repo, seed)
        exp_foreign(repo)
        repo.reset()
    finally:
        repo.close()

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write("\n".join(OUT) + "\n")
        print(f"\n결과를 {args.out} 에 저장했다")


if __name__ == "__main__":
    main_()
