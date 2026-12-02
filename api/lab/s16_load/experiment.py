"""16단계 실험: 부하 시험과 장애 실험. 응용 계층(실험 순서를 정하고 결과를 적는다).

    python experiment.py --reset            (s16_load 폴더에서. Docker 가 떠 있어야 한다. 약 115분)
    python experiment.py --reset steady ramp     실험 이름을 주면 그것만(결과는 results.txt 의 해당 절만 바꾼다)
    python experiment.py ramp                    --reset 없이: 이미 떠 있는 묶음(DB 스키마와 시드 데이터까지)을 그대로 쓴다.
                                                 처음이거나 --down 뒤에는 반드시 --reset 을 붙인다
    python experiment.py --down             묶음을 내린다(DB 볼륨까지)

이 컴퓨터의 Docker 에서만 돈다. 프로젝트 이름 books-load 의 컨테이너와 볼륨만 만들고 지운다(--reset 이면 처음에 지우고 다시 만든다).
다른 묶음(api-lab, books-prod, db 폴더의 lab)은 건드리지 않는다. 부하는 모두 이 컴퓨터 안(Docker 네트워크)으로만 보낸다.
결과(숫자)는 results.txt 에, 요청마다의 기록은 load/out/ 에 남는다(git 에 넣지 않는다).

나누는 계층
- load/stack.py   인프라: Docker, Toxiproxy, 지표 읽기, k6 실행
- load/analyze.py 도메인: 구간마다 p50·p95·p99·실패 비율, 한계 판정
- 이 파일         응용: 실험 순서, 장애를 넣는 시각, 결과 문장
"""

import argparse
import json
import platform
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "load"))

import analyze  # noqa: E402
import stack    # noqa: E402

RESULTS = HERE / "results.txt"
NAMES = ("list", "author", "detail", "me", "rent", "return", "pay", "login")
RAMP = dict(start=50, step=25, top=300, hold=20)
lines: list[str] = []


def say(text: str = "") -> None:
    print(text, flush=True)
    lines.append(text)


def ms(v) -> str:
    return "-" if v is None else f"{v:.0f}" if v >= 100 else f"{v:.1f}"


def step_line(w: analyze.Window) -> str:
    sent = f"  시작한 반복 {w.arrivals / w.seconds:6.1f}/초" if w.arrivals else ""
    return (f"  목표 {w.target:>3}/초{sent}  처리 {w.rps:6.1f}/초  p50 {ms(w.p50):>6}  p95 {ms(w.p95):>6}  p99 {ms(w.p99):>6}  "
            f"실패 {w.failures:>4}({w.fail_rate:.1%})  못 보냄 {w.dropped:>5.0f}  → {w.verdict()}")


def win_line(w: analyze.Window, marks: list[tuple[float, str]]) -> str:
    here = [m for t, m in marks if w.start <= t < w.start + w.seconds]
    cls = ", ".join(f"{k} {v}" for k, v in sorted(w.classes.items()) if k != "ok")
    return (f"  {w.start:5.0f}–{w.start + w.seconds:<4.0f}초  요청 {w.requests:>5}  p50 {ms(w.p50):>6}  p99 {ms(w.p99):>6}  "
            f"성공만 p99 {ms(w.ok_p99):>6}  못 보냄 {w.dropped:>4.0f}  {cls or '실패 없음'}"
            + (f"   ← {'; '.join(here)}" if here else ""))


def names_table(rec: analyze.Record, lo: float = 0, hi: float = float("inf")) -> None:
    for name, v in analyze.by_name(rec, NAMES, lo, hi).items():
        say(f"    {name:<7} {v['n']:>6}개  p50 {ms(v['p50']):>6}  p95 {ms(v['p95']):>6}  p99 {ms(v['p99']):>6}")


def cpu_lines(cpu: dict) -> None:
    for name in sorted(cpu):
        v = cpu[name]
        say(f"    {name:<8} CPU 평균 {v['cpu_avg']:6.1f}%  최대 {v['cpu_max']:6.1f}%  메모리(마지막) {v['mem']}")


def pool_lines(st: stack.Stack, before: dict, after: dict) -> None:
    for a in st.apps:
        def d(n):
            return stack.metric(after[a], n) - stack.metric(before[a], n)
        num = d("db_requests_num_total")
        say(f"    {a}: 연결 빌림 {num:.0f}번, 그중 기다림 {d('db_requests_queued_total'):.0f}번, 기다린 시간 합 "
            f"{d('db_requests_wait_ms_total') / 1000:.1f}초, 시간 초과 {d('db_requests_errors_total'):.0f}번, "
            f"덜어 냄 {d('http_shed_total'):.0f}개")


# --- 실험 한 번 ---
class Run:
    """k6 한 번과 그동안의 CPU, 지표, (있으면) 장애 넣기."""

    def __init__(self, st: stack.Stack, name: str, faults: list[tuple[float, str, callable]] | None = None, **k6env):
        self.st, self.name, self.faults, self.k6env = st, name, faults or [], k6env
        self.marks: list[tuple[float, str]] = []
        self.fault_error: BaseException | None = None

    def _fault_thread(self, started: threading.Event, t0_box: list) -> None:
        try:
            self._faults(started, t0_box)
        except BaseException as e:   # 장애를 넣지 못한 실행은 결과로 쓰면 안 된다. go() 가 이 오류로 실험을 멈춘다
            self.fault_error = e

    def _faults(self, started: threading.Event, t0_box: list) -> None:
        # 본 부하가 시작된 순간(첫 목록 요청이 서버 지표에 보일 때)을 기준으로 장애를 넣는다. setup(로그인) 시간과 떼어 놓으려는 것이다
        while not started.is_set():
            total = sum(stack.metric(stack.scrape(a), "http_requests_total", route="/v2/books") for a in self.st.apps)
            if total > 0:
                started.set()
            else:
                time.sleep(0.2)
        t0_box.append(time.time())
        t0 = time.monotonic()
        self.main_started = t0
        for at, label, action in self.faults:
            wait = at - (time.monotonic() - t0)
            if wait > 0:
                time.sleep(wait)
            action()
            self.marks.append((time.monotonic() - t0, label))

    def go(self) -> tuple[analyze.Record, dict, dict, dict]:
        self.st.reset_activity()
        before = {a: stack.scrape(a) for a in self.st.apps}
        sampler = stack.StatsSampler().start()
        started, t0_box = threading.Event(), []
        th = threading.Thread(target=self._fault_thread, args=(started, t0_box), daemon=True)
        th.start()
        try:
            summary = self.st.k6(self.name, **self.k6env)
        finally:
            started.set()
            th.join(timeout=120)
        if self.fault_error is not None:
            raise RuntimeError(f"{self.name}: 장애를 넣지 못했다. 이 실행은 결과로 쓰지 않는다") from self.fault_error
        if th.is_alive() or len(self.marks) != len(self.faults):
            raise RuntimeError(f"{self.name}: 장애 {len(self.faults)}개 중 {len(self.marks)}개만 넣었다. 이 실행은 결과로 쓰지 않는다")
        # CPU 는 본 부하가 시작된 뒤에 읽은 것만 센다(setup 의 로그인 400번이 섞이지 않게)
        cpu = sampler.stop(since=getattr(self, "main_started", None))
        after = {a: stack.scrape(a) for a in self.st.apps}
        rec = analyze.parse(str(stack.OUT / f"{self.name}.csv.gz"))
        say(f"  (기록 {self.name}: 이미지 {self.st.image_id()}, 서버 {len(self.st.apps)}대, "
            f"설정 {json.dumps(self.st.settings, ensure_ascii=False, sort_keys=True)}, k6 {json.dumps(self.k6env, ensure_ascii=False)})")
        if t0_box:
            # 장애 시각을 기록의 시작(첫 본 요청의 초) 기준으로 바꾼다. 지표를 0.2초 간격으로 보므로 0.2–1초 늦게 잡힐 수 있다
            shift = t0_box[0] - rec.start
            self.marks = [(t + shift, m) for t, m in self.marks]
        return rec, cpu, before, after


def summary_block(rec: analyze.Record, title: str, lo: float = 0, hi: float = float("inf")) -> analyze.Window:
    w = analyze.window(rec, lo, min(hi, (max(r.t for r in rec.requests) - rec.start + 1)))
    say(f"  {title}: 요청 {w.requests}개, 처리 {w.rps:.1f}/초, p50 {ms(w.p50)}ms, p95 {ms(w.p95)}ms, p99 {ms(w.p99)}ms, "
        f"실패 {w.failures}개({w.fail_rate:.2%}), 못 보낸 반복 {w.dropped:.0f}")
    return w


# --- 실험들 ---
def exp_steady(st: stack.Stack) -> None:
    say("[1] 정해진 비율로 섞인 요청 (서버 두 대 × CPU 2코어, 연결 묶음 5)")
    for rate in (50, 100):
        run = Run(st, f"steady{rate}", SCENARIO="steady", RATE=rate, DURATION="60s")
        rec, cpu, before, after = run.go()
        say(f" 초당 {rate}번 반복, 60초")
        summary_block(rec, "전체")
        say("  요청 종류별(ms):")
        names_table(rec)
        say("  응답 나눔: " + json.dumps(analyze.class_counts(rec), ensure_ascii=False))
        cpu_lines(cpu)
        pool_lines(st, before, after)
    say()


def limit_line(steps: list[analyze.Window]) -> str:
    bp, ok = analyze.breaking_point(steps), analyze.last_ok(steps)
    if ok is not None:
        return f"  → 한계: 처음 넘은 계단 {bp.target if bp else '없음'}/초, 그 앞 계단 {ok.target}/초(처리 {ok.rps:.1f}/초)"
    if bp is not None and steps and bp is steps[0]:
        return "  → 한계: 첫 계단부터 넘음"
    return f"  → 한계: 처음 넘은 계단 {bp.target if bp else '없음'}/초, 그 앞 계단은 판단 불가(요청 100개 미만)라 한계로 내놓지 않음"


def ramp_once(st: stack.Stack, name: str, wide: bool = False, recreate: bool = True,
              **settings) -> tuple[list[analyze.Window], dict, dict, dict]:
    if recreate:
        st.up_apps(wide=wide, **settings)
    run = Run(st, name, SCENARIO="ramp", RATE=RAMP["start"], STEP=RAMP["step"], TOP=RAMP["top"], HOLD=f"{RAMP['hold']}s")
    rec, cpu, before, after = run.go()
    steps = analyze.ramp_steps(rec, RAMP["start"], RAMP["step"], RAMP["top"], RAMP["hold"])
    for w in steps:
        say(step_line(w))
    say(limit_line(steps))
    last_ok = analyze.last_ok(steps)
    if last_ok is not None:
        lo = last_ok.start
        say(f"  한계 바로 앞 계단({last_ok.target}/초)의 요청 종류별(ms):")
        names_table(rec, lo, lo + last_ok.seconds)
    cpu_lines(cpu)
    pool_lines(st, before, after)
    return steps, cpu, before, after


def exp_ramp(st: stack.Stack) -> None:
    say(f"[2] 계단 부하로 한계 찾기: 초당 {RAMP['start']}번에서 {RAMP['step']}씩 {RAMP['top']}까지, 계단마다 {RAMP['hold']}초 "
        "(기준: 실패 1% 또는 p99 1초 넘음, 부하 도구가 정한 비율을 못 보냄)")
    say(" 기준 묶음: 서버 두 대 × CPU 2코어, 연결 묶음 5")
    ramp_once(st, "ramp_base")
    say()


def exp_pool(st: stack.Stack) -> None:
    say("[3] 병목 찾기: 연결 묶음을 5에서 20으로 (나머지는 [2]와 같다)")
    ramp_once(st, "ramp_pool20", BOOKS_POOL_SIZE=20)
    say(" 저자로 찾기의 실행 계획(EXPLAIN ANALYZE, 부하 없을 때):")
    plan = st.psql("EXPLAIN (ANALYZE, BUFFERS) SELECT id, title, author FROM books WHERE author = '저자 0123' ORDER BY id LIMIT 21")
    for line in plan.splitlines():
        say("    " + line)
    say(" 목록(조건 없음) 실행 계획:")
    for line in st.psql("EXPLAIN ANALYZE SELECT id, title, author FROM books ORDER BY id LIMIT 21").splitlines():
        say("    " + line)
    say()


def exp_wide(st: stack.Stack) -> None:
    say("[5] 시도 1(효과 없음): 서버를 네 대 × CPU 1코어로 나눔(CPU 합은 4코어로 같다, 연결 묶음 5). 기준 묶음과 번갈아 두 번씩")
    for i in (1, 2):
        say(f" 기준 {i}회차 (서버 두 대 × 2코어)")
        ramp_once(st, f"ramp_before{i}")
        say(f" 네 대로 나눈 뒤 {i}회차 (서버 네 대 × 1코어)")
        ramp_once(st, f"ramp_after{i}", wide=True)
    st.up_apps()
    say()


def exp_fix(st: stack.Stack) -> None:
    say("[5-3] 고친 뒤: 서버마다 비밀번호 해시를 동시에 하나만 계산(BOOKS_HASH_CONCURRENCY=1. 해시 설정은 그대로). "
        "요청 섞는 비율은 기본(로그인 2%). 고치기 전과 번갈아 두 번씩")
    for i in (1, 2):
        for label, settings in (("고치기 전", {}), ("고친 뒤", {"BOOKS_HASH_CONCURRENCY": "1"})):
            say(f" {label} {i}회차 (서버 두 대 × 2코어, 연결 묶음 5)")
            st.up_apps(**settings)
            thr0 = {a: stack.cpu_throttle(a) for a in st.apps}
            ramp_once(st, f"fix_{'after' if settings else 'before'}{i}", recreate=False)
            thr1 = {a: stack.cpu_throttle(a) for a in st.apps}
            say("  CPU 상한에 걸린 정도(셋업 로그인 400번 포함):")
            throttle_lines(thr0, thr1)
    st.up_apps()
    say()


def exp_fix_steady(st: stack.Stack) -> None:
    say("[5-4] 고치기 전과 뒤를 한계 근처의 고정 부하로: 초당 150번 60초, 번갈아 세 번씩(계단 부하는 계단 하나가 20초뿐이라 흔들림이 커서)")
    rows = []
    for i in (1, 2, 3):
        for label, settings in (("고치기 전", {}), ("고친 뒤", {"BOOKS_HASH_CONCURRENCY": "1"})):
            st.up_apps(**settings)
            thr0 = {a: stack.cpu_throttle(a) for a in st.apps}
            rec, cpu, before, after = Run(st, f"fixsteady_{'after' if settings else 'before'}{i}", SCENARIO="steady",
                                          RATE=150, DURATION="60s").go()
            thr1 = {a: stack.cpu_throttle(a) for a in st.apps}
            w = summary_block(rec, f"{label} {i}회차")
            login = analyze.by_name(rec, ("login",)).get("login")
            stall = sum(thr1[a].get("throttled_usec", 0) - thr0[a].get("throttled_usec", 0) for a in st.apps) / 1e6
            say(f"    로그인 p50 {ms(login['p50']) if login else '-'}ms, 두 서버가 CPU 상한으로 멈춘 시간 합 {stall:.1f}초"
                f"(셋업 로그인 포함), 판단 {w.verdict()}")
            rows.append((label, w.p99, w.dropped, stall))
    for label in ("고치기 전", "고친 뒤"):
        mine = [r for r in rows if r[0] == label]
        say(f"  {label}: p99 {', '.join(ms(r[1]) for r in mine)} / 못 보낸 반복 {', '.join(f'{r[2]:.0f}' for r in mine)}"
            f" / 멈춘 시간 {', '.join(f'{r[3]:.0f}초' for r in mine)}")
    st.up_apps()
    say()


def only(rec: analyze.Record, keep) -> analyze.Record:
    """요청 종류를 골라 낸 기록. 0초는 원래 기록과 같게 둔다(고른 요청의 첫 시각으로 옮겨 가지 않게)."""
    return analyze.Record(requests=[q for q in rec.requests if keep(q.name)],
                          outcomes=[o for o in rec.outcomes if keep(o[1])], dropped=rec.dropped,
                          arrivals=rec.arrivals, scenario_start=rec.start)


# 계단 부하 기록과 그 기록을 만든 실험(results.txt 의 절). 기준 조건(서버 두 대 × 2코어, 묶음 5, 로그인 2%, 해시 묶기 끔,
# 작업 프로세스 1개)인 기록에는 True
RAMP_RECORDS = [("ramp_base", "ramp", True), ("ramp_pool20", "pool", False),
                ("ramp_before1", "wide", True), ("ramp_after1", "wide", False),
                ("ramp_before2", "wide", True), ("ramp_after2", "wide", False),
                ("diag_login2_1", "diag", True), ("diag_login0_1", "diag", False),
                ("diag_login2_2", "diag", True), ("diag_login0_2", "diag", False),
                ("fix_before1", "fix", True), ("fix_after1", "fix", False),
                ("fix_before2", "fix", True), ("fix_after2", "fix", False),
                ("workers1_1", "workers", True), ("workers2_1", "workers", False),
                ("workers1_2", "workers", True), ("workers2_2", "workers", False),
                ("workers1_3", "workers", True), ("workers2_3", "workers", False)]


def section_images() -> dict[str, str]:
    """results.txt 의 절마다 적힌 이미지 태그."""
    out, current = {}, None
    if RESULTS.exists():
        for line in RESULTS.read_text(encoding="utf-8").splitlines():
            if line.startswith("## "):
                current = line[3:].strip()
            elif current and line.startswith("(돌린 때") and "이미지 " in line:
                out[current] = line.split("이미지 ", 1)[1].rstrip(")").split(",")[0].strip()
    return out


def exp_recount(st: stack.Stack) -> None:
    say("[2-2] 계단 부하 기록을 지금의 분석기로 다시 계산(새로 부하를 보내지 않는다). 2회차부터 구간은 요청이 끝난 때가 아니라 "
        "시작한 때로 나누고, 못 보낸 반복은 계단을 오르는 2초까지 세고, 요청 100개 미만 계단은 판단하지 않는다. "
        "2회차 전 기록은 시각이 초 단위이고 본 부하 시작 표시가 없어, 0초를 첫 요청이 시작한 때로 둔다")
    images = section_images()
    rows = []
    for name, section, baseline in RAMP_RECORDS:
        path = stack.OUT / f"{name}.csv.gz"
        if not path.exists():
            say(f"  {name}: 기록 없음")
            continue
        rec = analyze.parse(str(path))
        steps = analyze.ramp_steps(rec, RAMP["start"], RAMP["step"], RAMP["top"], RAMP["hold"])
        image = images.get(section, "?")
        say(f" {name} (절 {section}, 이미지 {image}{', 기준 조건' if baseline else ''})")
        for w in steps:
            say(step_line(w))
        say(limit_line(steps))
        bp, ok = analyze.breaking_point(steps), analyze.last_ok(steps)
        if baseline:
            rows.append((image, name, bp.target if bp else None, ok.rps if ok else None))
    say(" 기준 조건 실행을 이미지별로(한계 범위는 같은 이미지 안에서만 낸다):")
    for image in dict.fromkeys(r[0] for r in rows):
        mine = [r for r in rows if r[0] == image]
        rps = [r[3] for r in mine if r[3] is not None]
        say(f"  {image}: {len(mine)}번. 처음 넘은 계단 {', '.join(str(r[2]) for r in mine)}"
            f" / 그 앞 계단의 처리 {', '.join('-' if r[3] is None else f'{r[3]:.1f}' for r in mine)}"
            + (f" (범위 {min(rps):.1f}–{max(rps):.1f})" if rps else ""))
    say()


def exp_login_split(st: stack.Stack) -> None:
    say("[5-5] 로그인과 나머지 요청을 나눠 보기(새로 부하를 보내지 않고 5-2, 5-3, 5-4 의 기록을 다시 읽는다). "
        "로그인은 느린 요청이라 전체 p99 에 그대로 섞이므로, 로그인을 뺀 요청만의 꼬리를 본다")
    say(" 계단 부하에서 로그인 아닌 요청의 p99(계단 125, 150, 175):")
    for name in ("diag_login2_1", "diag_login0_1", "diag_login2_2", "diag_login0_2",
                 "fix_before1", "fix_after1", "fix_before2", "fix_after2"):
        path = stack.OUT / f"{name}.csv.gz"
        if not path.exists():
            say(f"    {name}: 기록 없음")
            continue
        steps = analyze.ramp_steps(only(analyze.parse(str(path)), lambda n: n != "login"),
                                   RAMP["start"], RAMP["step"], RAMP["top"], RAMP["hold"])
        say(f"    {name:<14} " + "  ".join(f"{w.target}: {ms(w.p99)}" for w in steps if w.target in (125, 150, 175)))
    say(" 초당 150번 고정 부하(5-4):")
    for name in ("fixsteady_before1", "fixsteady_after1", "fixsteady_before2", "fixsteady_after2",
                 "fixsteady_before3", "fixsteady_after3"):
        path = stack.OUT / f"{name}.csv.gz"
        if not path.exists():
            say(f"    {name}: 기록 없음")
            continue
        rec = analyze.parse(str(path))
        end = max(q.t for q in rec.requests) - rec.start + 1
        a = analyze.window(only(rec, lambda n: n != "login"), 0, end)
        b = analyze.window(only(rec, lambda n: n == "login"), 0, end)
        say(f"    {name:<18} 로그인 아닌 요청 {a.requests}개 p95 {ms(a.p95)} p99 {ms(a.p99)} | "
            f"로그인 {b.requests}개 p50 {ms(b.p50)} p99 {ms(b.p99)}")
    say()


def exp_ratelimit(st: stack.Stack) -> None:
    say("[4] 요청 수 제한을 켰을 때의 비용 (PostgreSQL 카운터. 한도는 넉넉히 둬 429 는 나지 않게: fixed:1000000/60)")
    for label, settings in (("끔", {}), ("켬", {"BOOKS_RATE_LIMIT": "fixed:1000000/60"})):
        st.up_apps(**settings)
        rec, cpu, before, after = Run(st, f"ratelimit_{'on' if settings else 'off'}", SCENARIO="steady", RATE=120,
                                      DURATION="40s").go()
        summary_block(rec, f"요청 수 제한 {label}, 초당 120번 40초")
        cpu_lines({k: v for k, v in cpu.items() if k in ("app1", "app2", "db")})
        pool_lines(st, before, after)
    st.up_apps()
    say()


def exp_spike(st: stack.Stack) -> None:
    say("[6] 급증: 초당 50번 20초 → 1초 만에 300번, 30초 유지 → 다시 50번 40초. 덜어 내기 없음 / 있음(서버마다 동시 처리 8개)")
    for label, settings in (("덜어 내기 없음", {}), ("덜어 내기 있음(BOOKS_MAX_INFLIGHT=8)", {"BOOKS_MAX_INFLIGHT": "8"})):
        st.up_apps(**settings)
        name = "spike_shed" if settings else "spike_plain"
        rec, cpu, before, after = Run(st, name, SCENARIO="spike", RATE=50, PEAK=300, BEFORE="20s", SPIKE_FOR="30s",
                                      AFTER="40s").go()
        say(f" {label}")
        for w in analyze.windows(rec, 5):
            say(win_line(w, [(20, "급증 시작"), (51, "급증 끝")]))
        summary_block(rec, "급증 30초 동안", 21, 51)
        ok_p = analyze.window(rec, 21, 51)
        say(f"  급증 동안(21–51초에 시작한 요청) 성공(2xx·3xx) {ok_p.classes.get('ok', 0)}개, 4xx {ok_p.classes.get('client', 0)}개, "
            f"성공만의 p99 {ms(ok_p.ok_p99)}ms. 응답 나눔(전체): " + json.dumps(analyze.class_counts(rec), ensure_ascii=False))
        recovered = next((w.start for w in analyze.windows(rec, 5) if w.start >= 51 and w.p99 is not None and w.p99 < 300
                          and w.failures == 0), None)
        say(f"  급증이 끝난 뒤 처음으로 '그 5초에 시작한 요청의 p99 300ms 미만, 실패 0' 인 구간(업무 성공률 회복과는 다른 기준): "
            f"{'%.0f초(끝난 뒤 %.0f초)' % (recovered, recovered - 51) if recovered is not None else '관찰 안에 없음'}")
        pool_lines(st, before, after)
    st.up_apps()
    say()


def exp_soak(st: stack.Stack) -> None:
    say("[7] 짧은 소크: 초당 100번 5분 (한계 계단(대개 125번)의 약 80%). 처음 1분과 마지막 1분 비교, 메모리, 표 크기")
    st.up_apps()
    rec, cpu, before, after = Run(st, "soak", SCENARIO="steady", RATE=100, DURATION="300s").go()
    end = max(r.t for r in rec.requests) - rec.start + 1
    summary_block(rec, "처음 1분", 0, 60)
    summary_block(rec, "마지막 1분", end - 60, end)
    for w in analyze.windows(rec, 60):
        say(f"    {w.start:4.0f}초부터 1분: p50 {ms(w.p50)}  p99 {ms(w.p99)}  실패 {w.failures}")
    cpu_lines({k: v for k, v in cpu.items() if k in ("app1", "app2", "db", "worker")})
    for a in (*st.apps, "db", "worker"):
        if a in cpu:
            say(f"    {a} 메모리(docker stats): 본 부하 시작 {cpu[a]['mem_first']} → 끝 {cpu[a]['mem']}")
    say("    표 크기: " + st.psql("SELECT 'sessions ' || count(*) FROM sessions UNION ALL SELECT 'rentals ' || count(*) FROM rentals "
                                  "UNION ALL SELECT 'notification_jobs ' || count(*) FROM notification_jobs "
                                  "UNION ALL SELECT 'payments ' || count(*) FROM payments").replace("\n", ", "))
    say()


def fault_run(st: stack.Stack, name: str, faults, seconds: int = 60, rate: int = 50, window: float = 5, **settings):
    st.up_apps(**settings)
    run = Run(st, name, faults=faults, SCENARIO="steady", RATE=rate, DURATION=f"{seconds}s", MEMBERS=100)
    rec, cpu, before, after = run.go()
    for w in analyze.windows(rec, window):
        say(win_line(w, run.marks))
    say("  응답 나눔: " + json.dumps(analyze.class_counts(rec), ensure_ascii=False))
    return rec, run, before, after


def exp_db(st: stack.Stack) -> None:
    say("[8] DB 장애 (Toxiproxy, 초당 50번 60초. 장애는 본 부하 시작 15초 뒤부터)")
    say(" 8-1. DB 응답을 100ms 늦춤(20초 동안)")
    fault_run(st, "db_latency", [(15, "DB +100ms", lambda: stack.toxic("db", "slow", "latency", latency=100)),
                                (35, "지연 풂", lambda: stack.clear_toxics("db"))])
    say(" 8-2. DB 끊기(10초 동안 연결 거절, 맺은 연결도 끊음)")
    fault_run(st, "db_down", [(15, "DB 끊음", lambda: stack.set_enabled("db", False)),
                             (25, "DB 다시 켬", lambda: stack.set_enabled("db", True))])
    say(" 8-3. DB 답 없음(15초 동안 데이터를 버린다. 연결은 끊지 않는다)")
    rec, run, before, after = fault_run(st, "db_blackhole", [(15, "DB 답 없음", lambda: stack.toxic("db", "hole", "timeout", timeout=0)),
                                                             (30, "답 없음 풂", lambda: stack.clear_toxics("db"))], seconds=75)
    for a in st.apps:
        say(f"    {a} 끝난 뒤 준비 확인: {stack.app_get(a, '/health/ready')[0]}, 연결 묶음 크기 "
            f"{stack.metric(after[a], 'db_pool_size'):.0f}, 쉬는 연결 {stack.metric(after[a], 'db_pool_available'):.0f}, "
            f"기다리는 요청 {stack.metric(after[a], 'db_requests_waiting'):.0f}")
    stack.reset_toxi()
    st.restart_apps()
    say()


def exp_payment(st: stack.Stack) -> None:
    say("[9] 결제 서비스 장애 (초당 50번 60초, 결제는 반복의 3%. 회로 차단기 5번 연속 실패면 10초 쉼)")
    say(" 9-1. 결제 서비스가 죽음(SIGKILL, 20초 뒤 다시 켬)")
    fault_run(st, "pay_kill", [(15, "결제 서비스 죽음", lambda: st.kill("payment")),
                              (35, "결제 서비스 다시 켬", lambda: st.start("payment"))])
    say(" 9-2. 결제 서비스가 3초씩 늦게 답함(읽기 시간 제한 2초보다 김) → 25초 뒤 결제 기능을 끔(기능 스위치) → 15초 뒤 지연을 풀고 다시 켬")
    rec, run, before, after = fault_run(st, "pay_slow", [
        (10, "결제 +3초", lambda: stack.toxic("payment", "slow", "latency", latency=3000)),
        (35, "결제 기능 끔", lambda: stack.write_flags({"payments": False})),
        (50, "지연 풂, 결제 기능 켬", lambda: (stack.clear_toxics("payment"), stack.write_flags({})))], seconds=70)
    say("  목록·책 한 권·내 정보 세 종류만의 p99, 그리고 결제 요청(구간은 요청이 시작된 때 기준):")
    for lo, hi, label in ((0, 10, "장애 전"), (12, 35, "결제 느림, 기능 켜짐"), (37, 50, "결제 기능 끔"), (52, 70, "회복 뒤")):
        others = [r.ms for r in rec.requests if r.name in ("list", "detail", "me") and lo <= r.t - rec.start < hi]
        pays = [r for r in rec.requests if r.name == "pay" and lo <= r.t - rec.start < hi]
        say(f"    {label:<14} {lo:>2}–{hi}초: 다른 요청 p99 {ms(analyze.percentile(others, 99))}ms, 결제 요청 {len(pays)}개 "
            f"p50 {ms(analyze.percentile([p.ms for p in pays], 50))}ms, 상태 {sorted({p.status for p in pays})}")
    stack.reset_toxi()
    stack.write_flags({})
    say()


def exp_mail(st: stack.Stack, title: bool = True, name: str = "mail_kill", **settings) -> None:
    if title:
        say("[10] 메일 서버가 죽음(SIGKILL 30초 뒤 다시 켬). 서버는 작업 표에 넣기만 하고 작업자가 보낸다(14단계). "
            "다시 시도는 최대 5번(기본)")
    counts = []

    def sample(label):
        counts.append((label, st.psql("SELECT status || ' ' || count(*) FROM notification_jobs GROUP BY status ORDER BY status")
                       .replace("\n", ", ")))

    fault_run(st, name, [(10, "메일 서버 죽음", lambda: (sample("죽이기 직전"), st.kill("smtp"))),
                               (40, "메일 서버 다시 켬", lambda: (sample("다시 켜기 직전"), st.start("smtp")))], seconds=60, **settings)
    sample("부하 끝")
    deadline = time.monotonic() + 240
    t0 = time.monotonic()
    while time.monotonic() < deadline:
        left = st.psql("SELECT count(*) FROM notification_jobs WHERE status IN ('queued', 'running')")
        if left == "0":
            break
        time.sleep(1)
    sample(f"부하 끝나고 {time.monotonic() - t0:.0f}초 뒤")
    for label, c in counts:
        say(f"    작업 표({label}): {c}")
    say()


def throttle_lines(before: dict, after: dict) -> None:
    for a in before:
        b, e = before[a], after[a]
        periods = e.get("nr_periods", 0) - b.get("nr_periods", 0)
        thr = e.get("nr_throttled", 0) - b.get("nr_throttled", 0)
        usec = e.get("throttled_usec", 0) - b.get("throttled_usec", 0)
        say(f"    {a}: CPU 몫(100ms)을 나눈 횟수 {periods}, 그중 몫을 다 써서 멈춘 횟수 {thr}"
            f"({thr / periods:.0%})" if periods else f"    {a}: 몫을 나눈 횟수 0", )
        if periods:
            say(f"           멈춰 있던 시간 합 {usec / 1e6:.1f}초")


def exp_diag(st: stack.Stack) -> None:
    say("[5-2] 병목 가려내기: 로그인(비밀번호 해시, argon2id 64MiB) 비율만 2% → 0% 로 바꾸고 [2]와 같은 계단 부하. "
        "번갈아 두 번씩. 서버마다 CPU 상한에 걸린 횟수(cgroup cpu.stat)도 본다")
    for i in (1, 2):
        for label, login in (("로그인 2%(기본)", "0.02"), ("로그인 0%(그 몫은 목록)", "0")):
            st.up_apps()
            say(f" {label} {i}회차 (서버 두 대 × 2코어, 연결 묶음 5)")
            thr0 = {a: stack.cpu_throttle(a) for a in st.apps}
            run = Run(st, f"diag_login{'0' if login == '0' else '2'}_{i}", SCENARIO="ramp", RATE=RAMP["start"],
                      STEP=RAMP["step"], TOP=RAMP["top"], HOLD=f"{RAMP['hold']}s", LOGIN_SHARE=login)
            rec, cpu, before, after = run.go()
            thr1 = {a: stack.cpu_throttle(a) for a in st.apps}
            steps = analyze.ramp_steps(rec, RAMP["start"], RAMP["step"], RAMP["top"], RAMP["hold"])
            for w in steps:
                say(step_line(w))
            say(limit_line(steps))
            cpu_lines({k: v for k, v in cpu.items() if k in (*st.apps, "db")})
            pool_lines(st, before, after)
            say("  CPU 상한에 걸린 정도(셋업 로그인 400번 포함):")
            throttle_lines(thr0, thr1)
    say()


def exp_workers(st: stack.Stack) -> None:
    say("[5-6] 서버 한 대 안의 uvicorn 작업 프로세스를 1개(기본) → 2개로. 바꾸는 것은 이것 하나다"
        "(같은 이미지, 같은 계단 부하, 서버 두 대 × CPU 2코어, 연결 묶음 5, 요청 수 제한 끔). 번갈아 세 번씩")
    say(" DB 연결 수 상한 계산: 서버 2대 × 프로세스 2개 × 연결 묶음 5 + 작업자 2 = 22 (max_connections 100 안. 묶음 크기는 그대로 둔다."
        " 그래서 프로세스 2개 쪽은 서버 한 대가 쓸 수 있는 연결이 5 → 10 으로 함께 늘어난다)")
    rows = []
    for i in (1, 2, 3):
        for workers in ("1", "2"):
            say(f" 작업 프로세스 {workers}개 {i}회차")
            st.up_apps(APP_WORKERS=workers)
            thr0 = {a: stack.cpu_throttle(a) for a in st.apps}
            steps, cpu, before, after = ramp_once(st, f"workers{workers}_{i}", recreate=False)
            thr1 = {a: stack.cpu_throttle(a) for a in st.apps}
            say("  CPU 상한에 걸린 정도(셋업 로그인 400번 포함):")
            throttle_lines(thr0, thr1)
            say("  DB 연결 수(부하 끝난 직후, 서버 쪽 사용자 books): " + st.psql(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = 'library' AND usename = 'books'"))
            if workers == "2":
                say("  (프로세스가 둘이면 /metrics 는 요청을 받은 프로세스 하나의 숫자라, 위 연결 묶음 줄은 서버 전체의 일부다)")
            bp, ok = analyze.breaking_point(steps), analyze.last_ok(steps)
            rows.append((workers, bp.target if bp else None, ok.rps if ok else None,
                         {a: cpu[a]["cpu_avg"] for a in st.apps if a in cpu}))
    for workers in ("1", "2"):
        mine = [r for r in rows if r[0] == workers]
        say(f"  작업 프로세스 {workers}개: 처음 넘은 계단 {', '.join(str(r[1]) for r in mine)} / 그 앞 계단의 처리 "
            f"{', '.join('-' if r[2] is None else f'{r[2]:.1f}' for r in mine)}/초")
    st.up_apps()
    say()


def exp_mail_retry(st: stack.Stack) -> None:
    say("[10-2] 같은 메일 서버 장애를, 다시 시도 횟수를 5 → 8 로 늘려서(간격 1, 2, 4… 초, 상한 60초. 8번이면 기다림 일곱 번의 합이 많아야 123초, 무작위라 평균은 그 절반쯤)")
    exp_mail(st, title=False, name="mail_kill_retry8", BOOKS_JOB_MAX_ATTEMPTS=8)
    st.up_apps()


EXPERIMENTS = {"steady": exp_steady, "ramp": exp_ramp, "pool": exp_pool, "ratelimit": exp_ratelimit, "wide": exp_wide,
               "diag": exp_diag, "fix": exp_fix, "fixsteady": exp_fix_steady, "workers": exp_workers,
               "loginsplit": exp_login_split, "recount": exp_recount, "spike": exp_spike, "soak": exp_soak, "db": exp_db,
               "payment": exp_payment, "mail": exp_mail, "mailretry": exp_mail_retry}


def header(tag: str) -> list[str]:
    docker = subprocess.run(["docker", "version", "--format", "{{.Server.Version}}"], capture_output=True, text=True).stdout.strip()
    k6 = subprocess.run(["docker", "run", "--rm", "grafana/k6:1.4.2", "version"], capture_output=True, text=True).stdout.strip()
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=HERE).stdout.strip()
    return [f"# 16단계 실험 결과 ({time.strftime('%Y-%m-%d %H:%M')})",
            f"# 명령: python experiment.py {' '.join(sys.argv[1:])}",
            f"# 기준 커밋 {commit} 위의 커밋하지 않은 변경. 이미지 태그 {tag}(이미지에 들어가는 파일의 내용 해시)",
            f"# Docker {docker}, {k6}, 파이썬 {platform.python_version()}, CPU {stack.os.cpu_count()}개(논리), 모두 이 컴퓨터 한 대",
            "# 묶음: Caddy → 서버(기본 두 대 × CPU 2코어, uvicorn 작업 프로세스 하나씩. 실험 5-6 만 둘) → Toxiproxy → PostgreSQL 17.12(CPU 4코어)",
            "# 데이터: 책 200,000권(저자 2,000명, 권수 1,000), 회원 2,000명. 요청 수 제한 끔(실험 4만 켬)",
            "# 시간 단위: ms. 처리 = 초당 요청 수. 반복 하나 = 요청 1–3개(대여와 결제는 여러 개)",
            ""]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("names", nargs="*", help=f"실험 이름({', '.join(EXPERIMENTS)}). 없으면 모두")
    parser.add_argument("--reset", action="store_true", help="books-load 묶음(DB 볼륨 포함)을 지우고 다시 만든다")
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
    stack.build(tag)
    if args.reset:
        st.down()
        st.up_base()
        st.seed()
    st.up_apps()
    head = header(tag)
    for line in head:
        say(line)
    for n in names:
        start = len(lines)
        t = time.monotonic()
        say(f"(돌린 때 {time.strftime('%Y-%m-%d %H:%M')}, 이미지 {tag})")
        EXPERIMENTS[n](st)
        say(f"  (실험 {n}: {time.monotonic() - t:.0f}초 걸림)")
        say()
        save_section(n, head, lines[start:])
    print(f"결과를 {RESULTS.name} 에 적었다")


def save_section(name: str, head: list[str], body: list[str]) -> None:
    """results.txt 에서 이 실험의 절만 바꾼다(실험 하나만 다시 돌려도 다른 절은 남게). 절은 '## 이름' 줄로 나눈다.
    맨 위 머리말은 마지막으로 돌린 실행의 것이고, 절마다 돌린 때와 이미지 태그를 따로 적는다."""
    sections: dict[str, list[str]] = {}
    if RESULTS.exists():
        current = None
        for line in RESULTS.read_text(encoding="utf-8").splitlines():
            if line.startswith("## "):
                current = line[3:].strip()
                sections[current] = []
            elif current is not None:
                sections[current].append(line)
    sections[name] = body
    order = [n for n in EXPERIMENTS if n in sections]
    text = "\n".join(head + [line for n in order for line in [f"## {n}"] + sections[n]]) + "\n"
    RESULTS.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
