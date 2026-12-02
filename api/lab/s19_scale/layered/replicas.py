"""19단계: 읽기 복제본 연결과 상태 감시. 인프라 계층에 속한다.

- 복제본마다 연결 묶음 하나와 회로 차단기 하나를 둔다
- 복제본마다 뒤에서 도는 스레드가 poll_interval 초마다 상태를 묻는다(복구 중인가, 받은 WAL 위치, 적용한 WAL 위치,
  마지막 적용 시각, 주 DB 와의 연결). 지연은 도메인 규칙(read_routing.replica_lag_ms)으로 정한다
- 어디로 보낼지는 도메인(read_routing.choose)이 정한다. 이 파일은 그 판단에 넣을 "복제본 상태"를 만들고, 몇 번 어디로 갔는지 센다
- 요청이 복제본에서 실패하면 회로 차단기에 알린다. 열려 있는 동안 그 복제본은 healthy=False 로 보인다(choose 가 고르지 않는다)
- 상태 확인이 stale_after 초 넘게 끝나지 않으면(답 없이 멈춘 복제본: 확인 질의도 멈춘다) 그 복제본도 healthy=False 로 본다.
  복제본마다 스레드를 따로 두는 것도 그 때문이다(한 복제본이 멈춰도 다른 복제본의 확인은 계속된다)

주 DB 를 고르지 않는다(주 DB 가 죽었을 때 복제본 하나를 주 DB 로 올리는 일은 이 단계에서 하지 않는다. 19-scale.md 의 "주 DB 장애").
"""

import threading
import time
from dataclasses import dataclass, field

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from . import read_routing
from .read_routing import ReplicaView, parse_lsn
from .resilience import CircuitBreaker

STATUS_SQL = """SELECT pg_is_in_recovery() AS recovering,
       pg_last_wal_receive_lsn()::text AS receive_lsn,
       pg_last_wal_replay_lsn()::text AS replay_lsn,
       (extract(epoch FROM clock_timestamp() - pg_last_xact_replay_timestamp()) * 1000)::float8 AS since_replay_ms,
       (SELECT status FROM pg_stat_wal_receiver LIMIT 1) AS receiver"""


@dataclass
class ReplicaNode:
    name: str
    pool: ConnectionPool
    breaker: CircuitBreaker
    reachable: bool = False          # 마지막 상태 확인이 성공했고, 복구 중(읽기 전용 복제본)이었다
    lag_ms: float | None = None
    replay_lsn: int | None = None
    checked_at: float = 0.0
    caught_up_at: float | None = None   # 받은 WAL 을 모두 적용한 것을 마지막으로 본 때(감시하는 쪽 시계)
    last_error: str = ""             # 오류 종류 이름만(주소, 비밀번호가 들어갈 수 있는 메시지는 남기지 않는다)


@dataclass
class RouteCounts:
    """읽기가 어디로 갔는지 센다. (대상 종류 primary/replica, 이유) → 수."""
    values: dict[tuple[str, str], int] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add(self, target: str, reason: str) -> None:
        kind = "primary" if target == read_routing.PRIMARY else "replica"
        with self.lock:
            self.values[(kind, reason)] = self.values.get((kind, reason), 0) + 1

    def snapshot(self) -> dict[tuple[str, str], int]:
        with self.lock:
            return dict(self.values)


class ReplicaSet:
    def __init__(self, urls: dict[str, str], *, pool_size: int = 5, pool_timeout: float = 1.0, connect_timeout: int = 2,
                 max_lag_ms: float = 1000.0, ryw: str = "off", poll_interval: float = 0.2, breaker: tuple[int, float] = (3, 5.0),
                 clock=time.time, start: bool = True, stale_after: float | None = None):
        if ryw not in read_routing.RYW_MODES:
            raise ValueError(f"ryw 는 {read_routing.RYW_MODES} 중 하나여야 한다: {ryw}")
        self.max_lag_ms = max_lag_ms
        self.ryw = ryw
        self.poll_interval = poll_interval
        self.stale_after = stale_after if stale_after is not None else max(1.0, poll_interval * 5)
        self.started = start
        self.pool_timeout = pool_timeout
        self.clock = clock
        self.counts = RouteCounts()
        self._turn = 0
        self._turn_lock = threading.Lock()
        kwargs = {"autocommit": True, "row_factory": dict_row, "connect_timeout": connect_timeout}
        self.nodes: dict[str, ReplicaNode] = {}
        for name, url in urls.items():
            # open=False 로 만들고 열 때 기다리지 않는다(복제본이 꺼져 있어도 서버는 뜬다. 상태 확인이 실패하면 주 DB 로 읽는다)
            pool = ConnectionPool(url, min_size=1, max_size=pool_size, open=False, timeout=pool_timeout, kwargs=kwargs,
                                  name=f"replica-{name}")
            pool.open(wait=False)
            self.nodes[name] = ReplicaNode(name, pool, CircuitBreaker(threshold=breaker[0], reset_after=breaker[1]))
        self._stop = threading.Event()
        self._threads = [threading.Thread(target=self._loop, args=(n,), name=f"replica-monitor-{n.name}", daemon=True)
                         for n in self.nodes.values()]
        if start:
            for t in self._threads:
                t.start()

    # --- 상태 감시 ---
    def _loop(self, node: ReplicaNode) -> None:
        self._poll(node)
        while not self._stop.wait(self.poll_interval):
            self._poll(node)

    def poll_once(self) -> None:
        for node in self.nodes.values():
            self._poll(node)

    def _poll(self, node: ReplicaNode) -> None:
        try:
            with node.pool.connection(timeout=max(self.pool_timeout, 0.5)) as conn:
                row = conn.execute(STATUS_SQL).fetchone()
        except (psycopg.Error, OSError, Exception) as e:   # 연결 묶음의 PoolTimeout 도 여기로 온다
            node.reachable, node.lag_ms, node.last_error = False, None, type(e).__name__
            node.checked_at = self.clock()
            return
        node.checked_at = self.clock()
        if not row["recovering"]:
            # 복구 중이 아니면 복제본이 아니다(누가 승격했거나 주소를 잘못 줌). 여기로 읽기를 보내면 두 주 DB 의 값이 섞일 수 있다
            node.reachable, node.lag_ms, node.last_error = False, None, "not_standby"
            return
        replay = None if row["replay_lsn"] is None else parse_lsn(row["replay_lsn"])
        receive = None if row["receive_lsn"] is None else parse_lsn(row["receive_lsn"])
        node.replay_lsn = replay
        node.reachable, node.last_error = True, ""
        if row["receiver"] != "streaming":
            # 주 DB 와의 연결이 끊겼다. receive = replay 라도 따라잡았다는 뜻이 아니다(새 WAL 을 받지 못할 뿐). 지연을 모름으로
            node.lag_ms = None
            node.last_error = "not_streaming"
            return
        if receive is not None and replay is not None and receive <= replay:
            node.caught_up_at = node.checked_at
        since_caught_up = None if node.caught_up_at is None else (node.checked_at - node.caught_up_at) * 1000
        node.lag_ms = read_routing.replica_lag_ms(receive, replay, row["since_replay_ms"], since_caught_up)

    # --- 판단에 넣을 상태 ---
    def views(self) -> list[ReplicaView]:
        now = self.clock()
        out = []
        for n in self.nodes.values():
            b = n.breaker
            broken = b.state == "open" and now - b.opened_at < b.reset_after
            # 감시 스레드를 돌릴 때만 "확인이 오래 끝나지 않음"을 본다(시험은 스레드 없이 상태를 직접 넣는다)
            silent = self.started and now - n.checked_at > self.stale_after
            out.append(ReplicaView(n.name, n.reachable and not broken and not silent, n.lag_ms, n.replay_lsn))
        return out

    def decide(self, policy: str, consistency: read_routing.Consistency) -> read_routing.Decision:
        with self._turn_lock:
            self._turn += 1
            turn = self._turn
        return read_routing.choose(policy, self.views(), consistency, self.clock(), self.max_lag_ms, self.ryw, turn)

    def close(self) -> None:
        self._stop.set()
        for t in self._threads:
            if t.is_alive():
                t.join(timeout=2)
        for n in self.nodes.values():
            n.pool.close()

    def status(self) -> list[dict]:
        """지표와 실험 기록용."""
        routable = {v.name: v.healthy for v in self.views()}
        return [{"name": n.name, "reachable": n.reachable, "routable": routable[n.name], "lag_ms": n.lag_ms,
                 "breaker": n.breaker.state, "error": n.last_error} for n in self.nodes.values()]
