"""18단계 실험: 캐시 계층. 응용 계층(실험 순서를 정하고 결과를 적는다).

    python experiment.py --reset                 (s18_cache 폴더에서. Docker 가 떠 있어야 한다. 약 60분)
    python experiment.py --reset modes           실험 이름을 주면 그것만(결과는 results.txt 의 해당 절만 바꾼다)
    python experiment.py race stampede           부하 묶음이 필요 없는 실험(api-lab 의 PostgreSQL 5470 과 Redis 6390 을 쓴다)
    python experiment.py --down                  부하 묶음을 내린다(DB 볼륨까지)

실험 두 가지 자리
- 부하 묶음(load/compose.yml, 프로젝트 books-cache): Caddy → 서버 두 대 → Toxiproxy → PostgreSQL, Redis. k6 로 인기 도서 읽기
  (load/k6/hot.js)를 보낸다. 실험 readlock, capacity, modes, redis_fault
- 이 컴퓨터의 파이썬 프로세스 하나 + api-lab 의 Redis(6390)와 PostgreSQL(5470): 서버 여러 대를 BookCache 여러 개로 흉내 낸다.
  순서와 시각을 정확히 맞춰야 하는 실험 race, stampede, staleness, keysize
api-lab 의 Redis 에는 "books:exp18:" 로 시작하는 키만 만들고 지운다. 다른 세션의 컨테이너는 건드리지 않는다.

나누는 계층
- load/stack.py   인프라: Docker, Toxiproxy, 지표 읽기, k6 실행
- load/analyze.py 도메인: 구간마다 p50·p95·p99·실패 비율
- 이 파일         응용: 실험 순서, 장애를 넣는 시각, 결과 문장
"""

import argparse
import json
import os
import platform
import random
import statistics
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "load"))
sys.path.insert(0, str(HERE))

import analyze  # noqa: E402
import stack    # noqa: E402

RESULTS = HERE / "results.txt"
LOCAL_REDIS = os.environ.get("BOOKS_TEST_REDIS_URL", "redis://api:api@127.0.0.1:6390/0")
LOCAL_ENV = "exp18"
DETAIL_ROUTE = "/v2/books/{book_id}"
MODES = ("off", "memory", "redis", "tiered")
RATE = 200          # 실험 modes, redis_fault 의 고정 비율(초당 요청). capacity 실험에서 네 방식 모두 기준 안이던 비율이다(캐시 없음의 한계는 약 270)
lines: list[str] = []


def say(text: str = "") -> None:
    print(text, flush=True)
    lines.append(text)


def ms(v) -> str:
    return "-" if v is None else f"{v:.0f}" if v >= 100 else f"{v:.1f}"


def pct(values: list[float], q: float) -> float | None:
    return analyze.percentile(values, q)


# --- 부하 묶음에서 한 번 돌리기 ---
class Run:
    """k6 한 번과 그동안의 지표, DB 트랜잭션 수, (있으면) 장애 넣기."""

    def __init__(self, st: stack.Stack, name: str, faults=None, **k6env):
        self.st, self.name, self.faults, self.k6env = st, name, faults or [], k6env
        self.marks: list[tuple[float, str]] = []
        self.fault_error: BaseException | None = None

    def _fault_thread(self, started: threading.Event, t0_box: list) -> None:
        try:
            while not started.is_set():
                if sum(stack.metric(stack.scrape(a), "http_requests_total", route=DETAIL_ROUTE) for a in self.st.apps) > 0:
                    started.set()
                else:
                    time.sleep(0.2)
            t0_box.append(time.time())
            t0 = time.monotonic()
            for at, label, action in self.faults:
                wait = at - (time.monotonic() - t0)
                if wait > 0:
                    time.sleep(wait)
                action()
                self.marks.append((time.monotonic() - t0, label))
        except BaseException as e:
            self.fault_error = e

    def go(self):
        before = {a: stack.scrape(a) for a in self.st.apps}
        xact0 = db_xacts(self.st)
        sampler = stack.StatsSampler().start()
        started, t0_box = threading.Event(), []
        th = threading.Thread(target=self._fault_thread, args=(started, t0_box), daemon=True)
        th.start()
        try:
            self.st.k6(self.name, script="hot.js", **self.k6env)
        finally:
            started.set()
            th.join(timeout=120)
        if self.fault_error is not None:
            raise RuntimeError(f"{self.name}: 장애를 넣지 못했다. 이 실행은 결과로 쓰지 않는다") from self.fault_error
        if len(self.marks) != len(self.faults):
            raise RuntimeError(f"{self.name}: 장애 {len(self.faults)}개 중 {len(self.marks)}개만 넣었다")
        self.cpu = sampler.stop()
        xacts = db_xacts(self.st) - xact0
        after = {a: stack.scrape(a) for a in self.st.apps}
        rec = analyze.parse(str(stack.OUT / f"{self.name}.csv.gz"))
        if t0_box:
            shift = t0_box[0] - rec.start
            self.marks = [(t + shift, m) for t, m in self.marks]
        say(f"  (기록 {self.name}: 이미지 {self.st.image_id()}, 설정 {json.dumps(self.st.settings, ensure_ascii=False, sort_keys=True)}, "
            f"k6 {json.dumps(self.k6env, ensure_ascii=False)})")
        return rec, before, after, xacts


def db_xacts(st: stack.Stack) -> int:
    """DB library 의 커밋된 트랜잭션 수(pg_stat_database). 책 한 권 읽기 = 트랜잭션 하나라 DB 로 간 읽기 수를 가늠한다.
    준비 확인(Caddy 가 서버마다 1초에 한 번), 작업자의 큐 확인도 섞인다(실험 idle 이 그 몫을 따로 잰다)."""
    return int(st.psql("SELECT xact_commit FROM pg_stat_database WHERE datname = 'library'"))


def cache_events(before: dict, after: dict, apps) -> dict[str, float]:
    out: dict[str, float] = {}
    for a in apps:
        for (n, lab), v in after[a].items():
            if n == "book_cache_events_total":
                ev = dict(lab)["event"]
                out[ev] = out.get(ev, 0) + v - before[a].get((n, lab), 0)
            if n == "book_cache_layer_hits_total":
                key = "layer_" + dict(lab)["layer"]
                out[key] = out.get(key, 0) + v - before[a].get((n, lab), 0)
    return out


def flush_redis(st: stack.Stack) -> None:
    """부하 묶음의 Redis 를 비운다(모드끼리 같은 조건: 빈 캐시에서 시작). 비밀번호는 표준 입력으로 넘겨 docker 명령줄과 오류 문장에
    남기지 않는다(교차검토 11번. 이 단계의 실험을 돌릴 때는 -e REDISCLI_AUTH=… 로 넘겨 docker 명령줄에 들어갔다)."""
    # 경고: 부하 묶음 전용 Redis(books-cache 묶음의 redis)의 키를 모두 지운다(FLUSHALL). 다른 Redis 를 가리키게 바꾸지 말 것
    print("경고: books-cache 묶음 전용 Redis 의 키를 모두 지운다(FLUSHALL)", file=sys.stderr)
    password = (stack.SECRETS / "redis_password").read_text(encoding="utf-8").rstrip("\n")
    # 줄바꿈 없이 보낸다(Windows 에서 글 모드 입력의 줄바꿈이 \r\n 이 되어 비밀번호 끝에 \r 이 붙는다)
    res = st.compose("exec", "-T", "redis", "sh", "-c", 'p=$(cat); REDISCLI_AUTH="$p" exec redis-cli --user api FLUSHALL',
                     input=password)
    if res.stdout.strip() != "OK":   # redis-cli 는 인증이 틀려도 종료 코드 0 이다
        raise RuntimeError("Redis 를 비우지 못했다(FLUSHALL 이 OK 가 아님)")


def window_line(label: str, w: analyze.Window) -> str:
    return (f"{label}: 요청 {w.requests}개, 처리 {w.rps:.1f}/초, p50 {ms(w.p50)}ms, p95 {ms(w.p95)}ms, p99 {ms(w.p99)}ms, "
            f"실패 {w.failures}개({w.fail_rate:.2%}), 못 보낸 반복 {w.dropped:.0f}")


def cpu_line(run: "Run") -> str:
    """컨테이너마다 CPU 평균과 최대(%. 100 = 코어 하나). docker stats 를 1–2초마다 읽은 값이다."""
    parts = [f"{n} {v['cpu_avg']:.0f}%(최대 {v['cpu_max']:.0f}%)" for n, v in sorted(run.cpu.items())
             if n in ("app1", "app2", "db", "redis", "proxy", "hub")]
    return "  CPU 평균: " + ", ".join(parts)


def last(rec: analyze.Record) -> float:
    return max(r.t for r in rec.requests) - rec.start + 1


# --- 실험들 (부하 묶음) ---
def exp_idle(st: stack.Stack) -> None:
    say("[idle] 요청이 없을 때 DB 트랜잭션 수(준비 확인, 작업자). 다른 실험의 DB 트랜잭션 수에서 이 몫을 빼서 읽는다")
    st.up_apps()
    time.sleep(5)
    x0 = db_xacts(st)
    time.sleep(30)
    say(f"  30초 동안 {db_xacts(st) - x0}개 → 초당 {(db_xacts(st) - x0) / 30:.1f}개")
    say()


def exp_readlock(st: stack.Stack) -> None:
    say("[0] 읽기 전용 조회의 행 잠금 (캐시 끔, 모든 요청이 책 1 하나, 초당 200개 30초)")
    say("    BOOKS_READ_LOCK=1: 17단계까지처럼 GET 도 SELECT … FOR UPDATE. 0: 18단계(잠그지 않음)")
    for i, lock in enumerate(("1", "0", "1", "0")):
        st.up_apps(BOOKS_BOOK_CACHE="off", BOOKS_READ_LOCK=lock)
        rec, before, after, xacts = Run(st, f"readlock{lock}_{i // 2 + 1}", SCENARIO="steady", RATE=200, DURATION="30s", HOT_BOOKS=1).go()
        say("  " + window_line(f"잠금 {'있음' if lock == '1' else '없음'}", analyze.window(rec, 0, last(rec))))
    say()


def exp_capacity(st: stack.Stack) -> None:
    say("[1] 처리 한계 (책 1만 권에 Zipf S=1.0, 초당 200개부터 200개씩 올림, 계단마다 15초. 한 번씩만 돌렸다)")
    for mode in MODES:
        st.up_apps(BOOKS_BOOK_CACHE=mode)
        if mode in ("redis", "tiered"):
            flush_redis(st)
        rec, before, after, xacts = Run(st, f"capacity_{mode}", SCENARIO="ramp", RATE=200, STEP=200, TOP=2000, HOLD="15s",
                                        MAX_VUS=600).go()
        steps = analyze.ramp_steps(rec, 200, 200, 2000, 15)
        say(f" {mode}")
        for w in steps:
            say(f"  목표 {w.target:>4}/초  처리 {w.rps:7.1f}/초  p50 {ms(w.p50):>6}  p95 {ms(w.p95):>6}  p99 {ms(w.p99):>6}  "
                f"실패 {w.failures:>5}({w.fail_rate:.1%})  못 보냄 {w.dropped:>5.0f}  → {w.verdict()}")
        ok = analyze.last_ok(steps)
        say(f"  → 기준(실패 1% 미만, p99 1초 미만)을 지킨 마지막 계단: {ok.target if ok else '없음'}/초")
    say()


def exp_capacity_fine(st: stack.Stack) -> None:
    say("[1-2] 처리 한계를 더 촘촘히 (실험 1 과 같은 부하, 초당 200개부터 50개씩 450개까지, 계단마다 15초. 한 번씩)")
    for mode in MODES:
        st.up_apps(BOOKS_BOOK_CACHE=mode)
        flush_redis(st)
        run = Run(st, f"capfine_{mode}", SCENARIO="ramp", RATE=200, STEP=50, TOP=450, HOLD="15s", MAX_VUS=600)
        rec, before, after, xacts = run.go()
        steps = analyze.ramp_steps(rec, 200, 50, 450, 15)
        say(f" {mode}")
        for w in steps:
            say(f"  목표 {w.target:>4}/초  처리 {w.rps:7.1f}/초  p50 {ms(w.p50):>6}  p95 {ms(w.p95):>6}  p99 {ms(w.p99):>6}  "
                f"실패 {w.failures:>5}({w.fail_rate:.1%})  못 보냄 {w.dropped:>5.0f}  → {w.verdict()}")
        ok = analyze.last_ok(steps)
        say(f"  → 기준을 지킨 마지막 계단: {ok.target if ok else '없음'}/초")
        say(cpu_line(run))
    say()


def exp_capacity_warm(st: stack.Stack) -> None:
    say("[1-4] 데운 뒤의 처리 한계 (실험 1-2 와 같은 계단 앞에 초당 100개 30초를 먼저 보낸다. 그 30초는 판정에서 뺀다. 방식마다 한 번씩)")
    say("    실험 1, 1-2 는 빈 캐시로 바로 계단을 시작했다(워밍업 없음). 빈 캐시에서 시작할 때의 몰림은 실험 3 이 따로 본다")
    for mode in MODES:
        st.up_apps(BOOKS_BOOK_CACHE=mode)
        flush_redis(st)
        run = Run(st, f"capwarm_{mode}", SCENARIO="ramp", RATE=200, STEP=50, TOP=450, HOLD="15s", MAX_VUS=600,
                  WARMUP=30, WARM_RATE=100)
        rec, before, after, xacts = run.go()
        steps = analyze.ramp_steps(rec, 200, 50, 450, 15, offset=30)
        warm = analyze.window(rec, 0, 30)
        say(f" {mode}  (데우는 30초: 요청 {warm.requests}개, p99 {ms(warm.p99)}ms, 못 보냄 {warm.dropped:.0f})")
        for w in steps:
            say(f"  목표 {w.target:>4}/초  처리 {w.rps:7.1f}/초  p50 {ms(w.p50):>6}  p95 {ms(w.p95):>6}  p99 {ms(w.p99):>6}  "
                f"실패 {w.failures:>5}({w.fail_rate:.1%})  못 보냄 {w.dropped:>5.0f}  → {w.verdict()}")
        ok = analyze.last_ok(steps)
        say(f"  → 기준을 지킨 마지막 계단: {ok.target if ok else '없음'}/초")
        ev = cache_events(before, after, st.apps)
        if mode != "off":
            say(f"  캐시: 적중 {ev.get('hit', 0):.0f}, DB 읽기 {ev.get('db_load', 0):.0f}, Redis 오류 {ev.get('error', 0):.0f}, "
                f"잠금 시간 초과 {ev.get('lock_timeout', 0):.0f}")
        say(cpu_line(run))
    say()


def exp_workers(st: stack.Stack) -> None:
    say("[1-3] 서버 CPU 가 병목인지 가려내기: 캐시 끔, 서버 한 대(컨테이너, CPU 2코어)의 uvicorn 작업 프로세스 1개와 2개")
    say("    실험 1-2 와 같은 계단(초당 200개부터 50개씩 450개까지, 계단마다 15초). 1, 2, 1, 2 순서로 두 번씩. CPU 는 컨테이너 단위(100% = 코어 하나)")
    for i, workers in enumerate(("1", "2", "1", "2")):
        st.up_apps(BOOKS_BOOK_CACHE="off", APP_WORKERS=workers)
        run = Run(st, f"workers{workers}_{i // 2 + 1}", SCENARIO="ramp", RATE=200, STEP=50, TOP=450, HOLD="15s", MAX_VUS=600)
        rec, before, after, xacts = run.go()
        steps = analyze.ramp_steps(rec, 200, 50, 450, 15)
        say(f" 작업 프로세스 {workers}개 ({i // 2 + 1}회)")
        for w in steps:
            say(f"  목표 {w.target:>4}/초  처리 {w.rps:7.1f}/초  p50 {ms(w.p50):>6}  p99 {ms(w.p99):>6}  못 보냄 {w.dropped:>5.0f}  → {w.verdict()}")
        ok = analyze.last_ok(steps)
        say(f"  → 기준을 지킨 마지막 계단: {ok.target if ok else '없음'}/초")
        say(cpu_line(run))
    st.up_apps()
    say()


def exp_modes(st: stack.Stack) -> None:
    say(f"[2] 캐시 방식 비교 (책 1만 권에 Zipf S=1.0, 초당 {RATE}개 60초, 같은 이미지에서 방식을 번갈아 세 번씩)")
    say("    캐시 수명 60초(지터 10%), 몰림 막기 lock, 2단 캐시의 1단 수명 2초. 매 실행 전 Redis 를 비우고 서버를 새로 만든다(빈 캐시에서 시작)")
    say("    '데워진 뒤' = 시작 30초 뒤부터 끝까지. DB 트랜잭션/초 에는 준비 확인과 작업자 몫(실험 idle)이 섞여 있다")
    table: dict[str, list[dict]] = {m: [] for m in MODES}
    for round_no in (1, 2, 3):
        for mode in MODES:
            st.up_apps(BOOKS_BOOK_CACHE=mode)
            flush_redis(st)
            run = Run(st, f"modes_{mode}_{round_no}", SCENARIO="steady", RATE=RATE, DURATION="60s")
            rec, before, after, xacts = run.go()
            whole, warm = analyze.window(rec, 0, last(rec)), analyze.window(rec, 30, last(rec))
            ev = cache_events(before, after, st.apps)
            loads = ev.get("db_load", whole.requests)
            row = {"whole": whole, "warm": warm, "xacts": xacts, "ev": ev, "hit": 1 - loads / whole.requests if mode != "off" else 0.0}
            table[mode].append(row)
            say(f" {round_no}회 {mode}")
            say("  " + window_line("전체", whole))
            say("  " + window_line("데워진 뒤", warm))
            extra = ""
            if mode == "tiered":
                extra = f", 1단 적중 {ev.get('layer_l1', 0):.0f}, 2단 적중 {ev.get('layer_l2', 0):.0f}"
            say(f"  DB 트랜잭션 {xacts}개({xacts / whole.seconds:.1f}/초), DB 읽기(캐시 지표) {ev.get('db_load', 0):.0f}, "
                f"적중 {ev.get('hit', 0):.0f}, 놓침 {ev.get('miss', 0):.0f}, 합쳐 기다림 {ev.get('coalesced', 0) + ev.get('lock_wait_hit', 0):.0f}, "
                f"Redis 오류 {ev.get('error', 0):.0f}{extra} → 적중률(1 − DB 읽기/요청) {row['hit']:.1%}")
            say(cpu_line(run))
            row["cpu"] = run.cpu
    say(" 요약(세 번의 범위. 가운데 값)")
    for mode in MODES:
        rows = table[mode]

        def rng(f):
            vals = sorted(f(r) for r in rows)
            return vals[0], statistics.median(vals), vals[-1]
        p50 = rng(lambda r: r["warm"].p50)
        p95 = rng(lambda r: r["warm"].p95)
        p99 = rng(lambda r: r["warm"].p99)
        tps = rng(lambda r: r["xacts"] / r["whole"].seconds)
        hit = rng(lambda r: r["hit"])
        fail = sum(r["whole"].failures for r in rows)
        def cpu_avg(name):
            vals = sorted(r["cpu"].get(name, {}).get("cpu_avg", 0) for r in rows)
            return statistics.median(vals)
        say(f"  {mode:<7} CPU 평균(세 번의 가운데) app1+app2 {cpu_avg('app1') + cpu_avg('app2'):.0f}%, db {cpu_avg('db'):.0f}%, "
            f"redis {cpu_avg('redis'):.0f}%, proxy {cpu_avg('proxy'):.0f}%")
        say(f"  {mode:<7} 데워진 뒤 p50 {ms(p50[0])}–{ms(p50[2])}({ms(p50[1])})  p95 {ms(p95[0])}–{ms(p95[2])}({ms(p95[1])})  "
            f"p99 {ms(p99[0])}–{ms(p99[2])}({ms(p99[1])})  DB 트랜잭션 {tps[0]:.0f}–{tps[2]:.0f}({tps[1]:.0f})/초  "
            f"적중률 {hit[0]:.1%}–{hit[2]:.1%}  실패 합 {fail}")
    say()


def exp_redis_fault(st: stack.Stack) -> None:
    say(f"[5] Redis 장애 (Redis 캐시, 초당 {RATE}개 70초. 장애는 본 부하 시작 20초 뒤부터 20초 동안. Toxiproxy 로 Redis 통로에 건다)")
    cases = [
        ("5-1", "느려짐 +300ms, 시간 제한 없음, 회로 차단기 없음", dict(BOOKS_REDIS_TIMEOUT="off", BOOKS_REDIS_BREAKER="off"), "slow"),
        ("5-2", "느려짐 +300ms, 시간 제한 50ms, 회로 차단기 없음", dict(BOOKS_REDIS_TIMEOUT="50", BOOKS_REDIS_BREAKER="off"), "slow"),
        ("5-3", "느려짐 +300ms, 시간 제한 50ms, 회로 차단기 5번/10초(기본)", dict(), "slow"),
        ("5-4", "끊김(연결 거절, 맺은 연결도 끊음), 기본 설정", dict(), "down"),
    ]
    for num, title, settings, kind in cases:
        say(f" {num}. {title}")
        st.up_apps(BOOKS_BOOK_CACHE="redis", **settings)
        flush_redis(st)
        if kind == "slow":
            faults = [(20, "Redis +300ms", lambda: stack.toxic("redis", "slow", "latency", latency=300)),
                      (40, "지연 풂", lambda: stack.clear_toxics("redis"))]
        else:
            faults = [(20, "Redis 끊음", lambda: stack.set_enabled("redis", False)),
                      (40, "Redis 다시 켬", lambda: stack.set_enabled("redis", True))]
        run = Run(st, f"redis_fault_{num}", faults=faults, SCENARIO="steady", RATE=RATE, DURATION="70s", MAX_VUS=1500)
        try:
            rec, before, after, xacts = run.go()
        finally:
            stack.reset_toxi()
        for w in analyze.windows(rec, 5):
            here = [m for t, m in run.marks if w.start <= t < w.start + w.seconds]
            cls = ", ".join(f"{k} {v}" for k, v in sorted(w.classes.items()) if k != "ok")
            say(f"  {w.start:5.0f}–{w.start + w.seconds:<4.0f}초  요청 {w.requests:>5}  p50 {ms(w.p50):>6}  p99 {ms(w.p99):>6}  "
                f"못 보냄 {w.dropped:>5.0f}  {cls or '실패 없음'}" + (f"   ← {'; '.join(here)}" if here else ""))
        ev = cache_events(before, after, st.apps)
        fails = sum(stack.metric(after[a], "redis_failures_total") - stack.metric(before[a], "redis_failures_total") for a in st.apps)
        short = sum(stack.metric(after[a], "redis_short_circuited_total") - stack.metric(before[a], "redis_short_circuited_total")
                    for a in st.apps)
        say(f"  Redis 실패 {fails:.0f}번, 회로가 열려 보내지 않음 {short:.0f}번, 캐시 오류로 DB 로 감 {ev.get('error', 0):.0f}번, "
            f"DB 트랜잭션 {xacts}개")
    say()


# --- 실험들 (이 컴퓨터의 파이썬 + api-lab 의 Redis, PostgreSQL) ---
def _local():
    from layered.book_cache import BookCache, CacheSettings, encode
    from layered.cache_memory import MemoryCacheStore
    from layered.cache_policy import Ttl
    from layered.cache_redis import RedisCacheStore
    from layered.cache_tiered import TieredCacheStore
    from layered.domain import Book
    return BookCache, CacheSettings, encode, MemoryCacheStore, Ttl, RedisCacheStore, TieredCacheStore, Book


T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)


def _book(Book, version: int):
    return Book(1, f"판 {version}", "저자", "9791100000001", 3, T0, version, T0)


class SlowDb:
    """진짜 PostgreSQL 에 SELECT pg_sleep(지연) 을 보내는 가짜 책 읽기. 동시에 몇 개가 DB 에 가 있는지도 센다."""

    def __init__(self, delay: float, max_conns: int = 40):
        from psycopg_pool import ConnectionPool
        from pg_support import TEST_URL   # 시험용 DB(library_s18_test). 표는 읽지 않고 pg_sleep 만 보낸다
        self.pool = ConnectionPool(TEST_URL, min_size=4, max_size=max_conns, open=True, timeout=30)
        self.delay = delay
        self.loads = 0
        self.inflight = 0
        self.peak = 0
        self.version = 1
        self._lock = threading.Lock()

    def load(self, Book):
        with self._lock:
            self.loads += 1
            self.inflight += 1
            self.peak = max(self.peak, self.inflight)
            version = self.version
        try:
            with self.pool.connection() as conn:
                conn.execute("SELECT pg_sleep(%s)", (self.delay,))
            return _book(Book, version)
        finally:
            with self._lock:
                self.inflight -= 1

    def close(self):
        self.pool.close()


def exp_stampede(st=None) -> None:
    BookCache, CacheSettings, encode, MemoryCacheStore, Ttl, RedisCacheStore, TieredCacheStore, Book = _local()
    seconds, threads, ttl, delay = 20, 64, 2.0, 0.05
    say(f"[3] 한꺼번에 몰림 (서버 두 대 흉내 = BookCache 둘과 Redis 연결 둘, 스레드 {threads}개가 한 키를 계속 읽음, {seconds}초)")
    say(f"    캐시 수명 {ttl}초(지터 없음: 키 하나라 지터는 효과가 없다), DB 읽기 하나 = PostgreSQL pg_sleep({delay})")
    say("    스레드마다 읽은 뒤 1ms 쉰다. 'DB 동시 최대'는 같은 순간에 DB 에 가 있던 읽기 수의 최댓값")
    for protect in ("none", "lock", "xfetch", "swr"):
        for round_no in (1, 2, 3):
            stores = [RedisCacheStore(LOCAL_REDIS, LOCAL_ENV, timeout=0.5) for _ in range(2)]
            stores[0].clear()
            settings = CacheSettings(Ttl(ttl, 0.0, stale=ttl if protect == "swr" else 0.0), protect=protect, lock_wait=1.0)
            caches = [BookCache(s, settings) for s in stores]
            db = SlowDb(delay)
            lat: list[float] = []
            lat_lock = threading.Lock()
            stop = time.monotonic() + seconds

            def worker(i):
                c = caches[i % 2]
                mine = []
                while time.monotonic() < stop:
                    t = time.perf_counter()
                    c.get(1, lambda: db.load(Book))
                    mine.append((time.perf_counter() - t) * 1000)
                    time.sleep(0.001)
                with lat_lock:
                    lat.extend(mine)
            ths = [threading.Thread(target=worker, args=(i,)) for i in range(threads)]
            for t in ths:
                t.start()
            for t in ths:
                t.join()
            expiries = seconds / ttl
            ev = {k: caches[0].stats.snapshot()[k] + caches[1].stats.snapshot()[k] for k in caches[0].stats.snapshot()}
            say(f"  {protect:<6} {round_no}회  읽기 {len(lat):>6}개  DB 읽기 {db.loads:>4}번(만료 한 번에 {db.loads / expiries:5.1f})  "
                f"DB 동시 최대 {db.peak:>2}  p50 {pct(lat, 0.5):6.2f}ms  p99 {pct(lat, 0.99):7.2f}ms  최대 {max(lat):7.1f}ms  "
                f"미리 채움 {ev['early_refresh']}, 옛 값 줌 {ev['stale_served']}, 잠금 기다려 받음 {ev['lock_wait_hit']}, "
                f"잠금 시간 초과 {ev['lock_timeout']}")
            for c in caches:
                c.close()
            db.close()
    say()


def exp_race(st=None) -> None:
    BookCache, CacheSettings, encode, MemoryCacheStore, Ttl, RedisCacheStore, TieredCacheStore, Book = _local()
    say("[4-1] 옛 값이 다시 채워지는 경쟁 (실제 Redis. 읽기 A 가 DB 를 읽는 동안 쓰기 B 가 커밋하고 지운다. 200번)")
    say("    A 의 DB 읽기는 0–20ms 무작위, B 는 A 가 읽기 시작한 뒤 0–10ms 에 커밋하고 바로 지운다. 끝난 뒤 캐시에 남은 판을 본다")
    from test_book_cache import NaiveStore   # 판 비교 없는 저장소(시험에서 쓰는 것과 같은 것)

    class NaiveRedis(RedisCacheStore):
        """판 비교 없이 HSET 으로 덮어쓰고, 무효화는 DEL 만 하는 Redis 저장소(흔히 처음 짜는 모양)."""

        def put(self, key, entry, ttl):
            k = self.prefix + key
            self.client.delete(k)
            self.client.hset(k, mapping={"v": entry.version, "p": entry.payload, "f": entry.fresh_until, "s": entry.stale_until,
                                         "l": entry.load_ms})
            self.client.pexpire(k, int(ttl * 1000))
            return True

        def invalidate(self, key, min_version, ttl):
            self.client.delete(self.prefix + key)
    rng = random.Random(18)
    for label, make in (("판 비교 없음(DEL 과 덮어쓰기)", lambda: NaiveRedis(LOCAL_REDIS, LOCAL_ENV, timeout=0.5)),
                        ("판 비교 Lua + 무효화 표시(18단계)", lambda: RedisCacheStore(LOCAL_REDIS, LOCAL_ENV, timeout=0.5))):
        stale = 0
        store = make()
        for i in range(200):
            store.clear()
            cache = BookCache(store, CacheSettings(Ttl(60, 0.0), protect="none"))
            state = {"v": 1}
            read_at = threading.Event()
            a_delay, b_delay = rng.uniform(0, 0.02), rng.uniform(0, 0.01)

            def load():
                v = state["v"]
                read_at.set()
                time.sleep(a_delay)
                return _book(Book, v)
            a = threading.Thread(target=lambda: cache.get(1, load))
            a.start()
            read_at.wait(2)
            time.sleep(b_delay)
            state["v"] = 2
            cache.invalidate(1, 2)
            a.join(2)
            final = cache.get(1, lambda: _book(Book, state["v"]))
            stale += final.version != 2
        store.clear()
        store.close()
        say(f"  {label:<28} 200번 중 옛 판(1)이 캐시에 남음 {stale}번")
    say()


def exp_staleness(st=None) -> None:
    BookCache, CacheSettings, encode, MemoryCacheStore, Ttl, RedisCacheStore, TieredCacheStore, Book = _local()
    say("[4-2] 고친 뒤 다른 서버가 새 값을 줄 때까지 (서버 A 에서 고침, 서버 B 가 1ms 마다 읽음. 20번의 가운데 값과 최댓값)")
    say("    캐시 수명 5초(지터 없음), 2단 캐시의 1단 수명 2초. memory 는 서버마다 따로인 메모리 캐시, redis 는 공유 Redis 하나")
    for mode in ("memory", "redis", "tiered"):
        waits = []
        for i in range(20):
            if mode == "memory":
                stores = [MemoryCacheStore(), MemoryCacheStore()]
            elif mode == "redis":
                stores = [RedisCacheStore(LOCAL_REDIS, LOCAL_ENV, timeout=0.5) for _ in range(2)]
            else:
                stores = [TieredCacheStore(MemoryCacheStore(), RedisCacheStore(LOCAL_REDIS, LOCAL_ENV, timeout=0.5), local_ttl=2.0)
                          for _ in range(2)]
                for s in stores:
                    s.listener.connected.wait(3)
            stores[0].clear()
            settings = CacheSettings(Ttl(5.0, 0.0), protect="lock")
            a, b = BookCache(stores[0], settings), BookCache(stores[1], settings)
            version = {"v": 1}
            a.get(1, lambda: _book(Book, version["v"]))
            b.get(1, lambda: _book(Book, version["v"]))
            time.sleep(random.uniform(0, 1.0))      # 채운 뒤 아무 때나 고친다
            version["v"] = 2
            t = time.perf_counter()
            a.invalidate(1, 2)
            while b.get(1, lambda: _book(Book, version["v"])).version != 2:
                time.sleep(0.001)
                if time.perf_counter() - t > 10:
                    break
            waits.append((time.perf_counter() - t) * 1000)
            for c in (a, b):
                c.close()
            for s in stores:
                s.close()
        say(f"  {mode:<7} 가운데 {statistics.median(waits):8.1f}ms  최대 {max(waits):8.1f}ms  최소 {min(waits):6.1f}ms")
    say()


def exp_keysize(st=None) -> None:
    BookCache, CacheSettings, encode, MemoryCacheStore, Ttl, RedisCacheStore, TieredCacheStore, Book = _local()
    from layered.ports import CacheEntry
    say("[6] 키 크기와 메모리 (api-lab 의 Redis 8.2.11, 책 10,000권을 넣고 used_memory 차이를 잰다)")
    store = RedisCacheStore(LOCAL_REDIS, LOCAL_ENV, timeout=2)
    store.clear()
    info0 = store.client.info("memory")["used_memory"]
    now = time.time()
    book = Book(123456, "부하 시험 책 123456", "저자 0457", "9790000123456", 1000, T0, 3, T0)
    payload = encode(book)
    pipe_n = 0
    for i in range(1, 10001):
        b = Book(i, f"부하 시험 책 {i}", f"저자 {i % 2000 + 1:04d}", f"979{i:010d}", 1000, T0, 1, T0)
        store.put(f"book:{i}", CacheEntry(1, encode(b), now + 600, now + 600, 1.2), 600)
        pipe_n += 1
    info1 = store.client.info("memory")["used_memory"]
    per_key = (info1 - info0) / pipe_n
    say(f"  키 이름 예: {store.prefix}book:123456 ({len((store.prefix + 'book:123456').encode())}바이트)")
    say(f"  값(본문 JSON) {len(payload)}바이트, MEMORY USAGE(키 하나) {store.memory_usage('book:1')}바이트")
    say(f"  1만 권을 넣은 used_memory 차이 {info1 - info0:,}바이트 → 한 권에 약 {per_key:.0f}바이트")
    say(f"  64MB 상한(실습 설정)에 넣을 수 있는 책: 약 {64 * 1024 * 1024 / per_key:,.0f}권(Redis 자체가 쓰는 몫은 빼지 않은 어림)")
    say(f"  책 20만 권 전부: 약 {200_000 * per_key / 1024 / 1024:.0f}MB")
    store.clear()
    store.close()
    say()


def exp_hitmodel(st=None) -> None:
    say("[2-2] 적중률 차이 계산 (부하 없이 계산만. 실험 2 와 같은 분포를 흉내 낸다)")
    say("    책 1만 권 Zipf S=1.0, 초당 200개 60초(1만 2천 개), 서버 두 대에 번갈아(Caddy round_robin), 수명 60초 지터 10%,")
    say("    2단 캐시의 1단 수명 2초. 몰림 막기·지연은 흉내 내지 않는다. 난수 씨앗 다섯 개의 평균")
    import bisect
    n, rate, seconds = 10_000, 200, 60
    weights = [1 / k for k in range(1, n + 1)]
    total = sum(weights)
    cdf, acc = [], 0.0
    for w in weights:
        acc += w / total
        cdf.append(acc)
    sums = {"distinct": 0, "memory": 0, "redis": 0, "l1": 0, "l2": 0}
    seeds = (1, 2, 3, 4, 5)
    for seed in seeds:
        rng = random.Random(seed)
        reqs = [(i / rate, min(bisect.bisect_left(cdf, rng.random()), n - 1)) for i in range(rate * seconds)]
        sums["distinct"] += len({b for _, b in reqs})

        def misses(split: bool) -> int:
            expires: dict = {}
            m = 0
            for i, (t, b) in enumerate(reqs):
                key = (i % 2, b) if split else b
                if expires.get(key, -1) <= t:
                    m += 1
                    expires[key] = t + 60 * (1 - 0.1 * rng.random())
            return m
        sums["memory"] += misses(True)
        sums["redis"] += misses(False)
        l1: dict = {}
        l2: dict = {}
        for i, (t, b) in enumerate(reqs):
            s_ = i % 2
            if l1.get((s_, b), -1) > t:
                sums["l1"] += 1
                continue
            if l2.get(b, -1) > t:
                sums["l2"] += 1
            else:
                l2[b] = t + 60 * (1 - 0.1 * rng.random())
            l1[(s_, b)] = min(t + 2, l2[b])
    k = len(seeds)
    say(f"  서로 다른 책: 평균 {sums['distinct'] / k:.0f}권")
    say(f"  놓침(계산): memory {sums['memory'] / k:.0f}, redis {sums['redis'] / k:.0f}  → 적중률 memory {1 - sums['memory'] / k / 12000:.1%}, "
        f"redis {1 - sums['redis'] / k / 12000:.1%}")
    say(f"  2단 캐시(계산): 1단 적중 {sums['l1'] / k:.0f}, 2단 적중 {sums['l2'] / k:.0f}")
    say()


LOCAL_EXPERIMENTS = {"hitmodel": exp_hitmodel, "race": exp_race, "staleness": exp_staleness, "stampede": exp_stampede, "keysize": exp_keysize}
STACK_EXPERIMENTS = {"idle": exp_idle, "readlock": exp_readlock, "capacity": exp_capacity, "capacity_fine": exp_capacity_fine,
                     "capacity_warm": exp_capacity_warm,
                     "workers": exp_workers,
                     "modes": exp_modes,
                     "redis_fault": exp_redis_fault}
EXPERIMENTS = {**STACK_EXPERIMENTS, **LOCAL_EXPERIMENTS}


def commit() -> str:
    return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=HERE).stdout.strip()


def header(tag: str) -> list[str]:
    docker = subprocess.run(["docker", "version", "--format", "{{.Server.Version}}"], capture_output=True, text=True).stdout.strip()
    return [f"# 18단계 실험 결과 (마지막으로 돌린 때 {time.strftime('%Y-%m-%d %H:%M')}, 기준 커밋 {commit()}, 내용 해시 {tag})",
            "# 실험마다 돌린 코드가 다를 수 있다. 절마다 첫 줄에 돌린 때, 기준 커밋(그 위의 커밋하지 않은 변경 포함), 내용 해시를 적었다",
            "# 내용 해시 = 이미지에 들어가는 파일(layered/ 등)의 내용 해시. 서버 코드가 같으면 같다",
            f"# Docker {docker}, k6 1.4.2, 파이썬 {platform.python_version()}, CPU {os.cpu_count()}개(논리), 모두 이 컴퓨터 한 대",
            "# 부하 묶음: Caddy → 서버 두 대(CPU 2코어씩, uvicorn 작업 프로세스 하나씩) → Toxiproxy → PostgreSQL 17.12(CPU 4코어), Redis 8.2.11(CPU 1코어)",
            "# 부하 묶음 데이터: 책 200,000권, 회원 2,000명. 요청 수 제한 끔. 부하는 책 한 권 읽기(GET /v2/books/{id})만",
            "# 이 컴퓨터 실험(race, staleness, stampede, keysize): 파이썬 한 프로세스 + api-lab 의 Redis(6390), PostgreSQL(5470)",
            "# 시간 단위: ms. 처리 = 초당 요청 수",
            ""]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("names", nargs="*", help=f"실험 이름({', '.join(EXPERIMENTS)}). 없으면 모두")
    parser.add_argument("--reset", action="store_true", help="books-cache 묶음(DB 볼륨 포함)을 지우고 다시 만든다")
    parser.add_argument("--down", action="store_true")
    args = parser.parse_args()
    stack.make_secrets()
    tag = stack.content_tag()
    st = stack.Stack(tag)
    if args.down:
        st.down()
        return
    names = args.names or list(EXPERIMENTS)
    unknown = [n for n in names if n not in EXPERIMENTS]
    if unknown:
        sys.exit(f"모르는 실험: {unknown}")
    if any(n in STACK_EXPERIMENTS for n in names):
        stack.build(tag)
        if args.reset:
            st.down()
            st.up_base()
            st.seed()
    head = header(tag)
    for line in head:
        say(line)
    for n in names:
        start = len(lines)
        t = time.monotonic()
        say(f"(돌린 때 {time.strftime('%Y-%m-%d %H:%M')}, 기준 커밋 {commit()} 위의 커밋하지 않은 변경, 내용 해시 {tag})")
        EXPERIMENTS[n](st)
        say(f"  (실험 {n}: {time.monotonic() - t:.0f}초 걸림)")
        say()
        save_section(n, head, lines[start:])
    print(f"결과를 {RESULTS.name} 에 적었다")


def save_section(name: str, head: list[str], body: list[str]) -> None:
    """results.txt 에서 이 실험의 절만 바꾼다(실험 하나만 다시 돌려도 다른 절은 남게). 절은 '## 이름' 줄로 나눈다."""
    sections: dict[str, list[str]] = {}
    if RESULTS.exists():
        current = None
        for line in RESULTS.read_text(encoding="utf-8").splitlines():
            if line.startswith("## "):
                current = line[3:].strip()
                sections[current] = []
            elif current is not None:
                sections[current].append(line)
    sections = {k: v for k, v in sections.items() if k in EXPERIMENTS}   # 16단계에서 복사해 온 절은 버린다
    sections[name] = body
    order = [n for n in EXPERIMENTS if n in sections]
    text = "\n".join(head + [line for n in order for line in [f"## {n}"] + sections[n]]) + "\n"
    RESULTS.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
