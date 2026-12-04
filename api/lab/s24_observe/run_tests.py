"""시험을 묶음으로 나눠 돌린다(12단계). 표준 라이브러리 unittest 만 쓴다.

    python run_tests.py unit        가장 빠른 묶음: 단위 시험과 응용 계층 시험(가짜 저장소). HTTP 도 DB 도 없다. 고칠 때마다 돌린다(몇 초)
    python run_tests.py fast        빠른 묶음: unit + API 시험(메모리 저장소, TestClient). DB 없이 돈다. 커밋 전에 돌린다(1분 안쪽)
    python run_tests.py slow        느린 묶음: PostgreSQL 통합, 동시성, 계약(OpenAPI 문서 대조), 실제로 기다리는 시험
    python run_tests.py all         모두(= python -m unittest). 병합 전에 돌린다
    python run_tests.py inventory   시험마다 종류와 묶음을 정해 표로 센다(돌리지 않는다)
    덧붙일 수 있는 것: -v(시험 이름을 하나씩), --durations N(오래 걸린 시험 N개)

묶음을 정하는 규칙(한 곳에 모았다)
1. 느린 묶음: pg_support.needs_pg 가 붙은 시험(uses_pg 표시), 또는 아래 SLOW 에 적은 시험
   빠른 묶음 가운데 모듈 기본 종류가 API 인 시험을 뺀 나머지가 unit 묶음이다
2. 종류: KIND_OVERRIDES(모듈.클래스 또는 모듈.클래스.메서드) → uses_pg 면 "PostgreSQL 통합" → MODULE_KINDS(모듈 기본값)
새 시험 파일을 만들면 MODULE_KINDS 에 한 줄 더한다. 빠뜨리면 inventory 가 "분류 안 됨"으로 보여 준다.

pytest 를 쓰지 않은 이유: 이 저장소의 1–11단계 시험이 모두 unittest 로 돼 있고, 묶음 나누기는 표시(속성) 하나와 이 파일로 충분했다.
pytest 의 표시(mark)와 -m 선택, 병렬 실행(pytest-xdist)이 필요해질 만큼 시험이 늘면 그때 바꾼다(문서 12).
"""

import argparse
import sys
import unittest
from collections import Counter

UNIT, APP, API, PG, CONCURRENCY, CONTRACT = ("단위(도메인·작은 부품)", "응용 + 가짜 구현", "API(메모리 저장소)",
                                             "PostgreSQL 통합", "동시성", "계약(OpenAPI)")
REDIS = "Redis 통합"   # 18단계: 실제 Redis(127.0.0.1:6390)가 있어야 도는 시험. 없으면 건너뛴다
KINDS = (UNIT, APP, API, PG, REDIS, CONCURRENCY, CONTRACT)

MODULE_KINDS = {
    "test_domain": UNIT, "test_cursor": UNIT, "test_http_cache": UNIT, "test_ratelimit": UNIT, "test_resilience": UNIT,
    "test_passwords": UNIT, "test_logging": UNIT, "test_guard": UNIT, "test_run_tests": UNIT, "test_secret_scan": UNIT,
    "test_notifications": UNIT, "test_notification_service": APP, "test_smtp_mailer": APP,  # 14단계
    "test_notification_api": API, "test_pg_queue": PG, "test_broker": PG,
    "test_env_secrets": UNIT, "test_deploy_gate": UNIT, "test_health": API, "test_pg_health": PG,  # 15단계
    "test_load_shed": API, "test_load_analyze": UNIT,  # 16단계
    "test_cache_policy": UNIT, "test_book_cache": APP, "test_book_cache_api": API,  # 18단계
    "test_redis_cache": REDIS, "test_pg_read_lock": PG,
    "test_read_routing": UNIT, "test_pg_replica_routing": PG, "test_sharding": UNIT,  # 19단계
    "test_split_kernel": UNIT, "test_split_services": APP, "test_split_http": API,  # 20단계
    "test_split_contract": CONTRACT, "test_split_pg": PG,
    "test_consist_domain": UNIT, "test_consist_flow": APP, "test_consist_http": API, "test_consist_pg": PG,  # 21단계
    "test_events_domain": UNIT, "test_events_contract": CONTRACT, "test_events_http": API, "test_events_pg": PG,  # 22단계
    "test_events_broker": PG,
    "test_changes_domain": UNIT, "test_changes_pg": PG,  # 23단계
    "test_observe_domain": UNIT, "test_observe_infra": UNIT, "test_observe_pg": PG,  # 24단계
    "test_observe_rules": CONTRACT,  # 24단계: 경보 규칙을 promtool 로(Docker 이미지 안)
    "test_auth_service": APP, "test_payment_service": APP, "test_payment_gateway": APP,
    "test_api": API, "test_cache_api": API, "test_pagination_api": API, "test_versioning": API, "test_payment_api": API,
    "test_request_id": API, "test_security_http": API, "test_access_matrix": API,
    "test_openapi_contract": CONTRACT, "test_compat": CONTRACT,
    "test_pg_repository": PG, "test_pg_payments": PG, "test_pg_last_defense": PG, "test_concurrency": CONCURRENCY,
}

# 여러 스레드로 동시에 보내는 시험. 저장소가 메모리면 느린 묶음이 아니어도 종류는 동시성이다
KIND_OVERRIDES = {
    "test_split_kernel.BulkheadRules": CONCURRENCY,
    "test_split_http.TransportFailures.test_bulkhead_rejects_while_slot_is_busy": CONCURRENCY,
    "test_consist_pg.RentalDedupePg.test_eight_same_requests_without_key_make_one_rental": CONCURRENCY,
    "test_consist_pg.RentalDedupePg.test_eight_same_key_requests_replay_one": CONCURRENCY,
    "test_consist_pg.SagaPg.test_one_saga_is_claimed_by_one_worker": CONCURRENCY,
    "test_consist_pg.PaymentReconcilePg.test_refund_claimed_once": CONCURRENCY,
    "test_consist_pg.PointsLedgerPg.test_concurrent_awards_count_once": CONCURRENCY,
    "test_consist_pg.PointsLedgerPg.test_award_and_revoke_racing_always_net_zero": CONCURRENCY,
    "test_events_pg.Board.test_concurrent_events_of_one_rental_are_serialized": CONCURRENCY,
    "test_cache_api.ContractForNewResponses": CONTRACT,
    "test_payment_api.Contract": CONTRACT,
    "test_auth_service.Refresh.test_concurrent_refresh_only_one_wins": CONCURRENCY,
    "test_payment_service.IdempotentRequests.test_concurrent_same_key_processes_once": CONCURRENCY,
    "test_pg_payments.Payments.test_concurrent_claim_second_waits_for_first_commit": CONCURRENCY,
    "test_pg_payments.Payments.test_many_concurrent_requests_one_payment": CONCURRENCY,
    "test_pg_payments.Payments.test_member_and_admin_pay_same_rental_at_once": CONCURRENCY,
    "test_pg_repository.Accounts.test_concurrent_take_session_only_one_wins": CONCURRENCY,
    "test_pg_repository.SuspendVsIssue": CONCURRENCY,
    "test_book_cache.Stampede": CONCURRENCY,
    "test_redis_cache.Outage": APP,   # 답하지 않는 가짜 Redis(소켓)로 돈다. 실제 Redis 는 필요 없다
    "test_ratelimit.PgCounter.test_concurrent_increments_are_not_lost": CONCURRENCY,
    "test_versioning.PgDateMode.test_two_first_requests_at_once_pin_one_value": CONCURRENCY,
    "test_pg_queue.Queue.test_same_key_concurrently_one_row": CONCURRENCY,
    "test_pg_queue.Queue.test_skip_locked_does_not_wait": CONCURRENCY,
    "test_pg_queue.Queue.test_four_workers_each_job_once": CONCURRENCY,
    "test_pg_queue.Queue.test_concurrent_schedulers_one_job_per_rental": CONCURRENCY,
}

# PostgreSQL 은 안 쓰지만 느린 시험(이유를 함께 적는다). 모듈 이름만 적으면 그 모듈 전체다
SLOW = {
    "test_openapi_contract": "앱을 버전 방식 네 가지로 만들고 문서 전체를 만들어 대조한다(모듈 전체 약 13초)",
    "test_compat": "클라이언트 흉내로 앱을 여러 번 만든다",
    "test_cache_api.ContractForNewResponses": "문서 전체를 만들어 대조한다",
    "test_payment_api.Contract": "문서 전체를 만들어 대조한다",
    "test_auth_service.Revocation.test_jwt_suspend_waits_for_expiry": "JWT 가 실제로 만료되기를 2.1초 기다린다",
    "test_run_tests": "묶음 규칙을 확인하려고 모든 시험 파일(계약 시험 포함)을 불러온다",
    "test_access_matrix.Matrix": "모든 주소 × 네 사람으로 요청을 보낸다(앱 하나에 약 9초)",
    "test_smtp_mailer.Smtp.test_timeout_is_temporary": "가짜 메일 서버의 늦은 응답(1.5초)을 기다려 시간 초과를 낸다",
    "test_redis_cache": "실제 Redis 나 답하지 않는 가짜 Redis 로 시간 제한을 기다린다",
}


def _iter_tests(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _iter_tests(item)
        else:
            yield item


def _names(test) -> tuple[str, str, str]:
    cls = type(test)
    return cls.__module__, f"{cls.__module__}.{cls.__name__}", f"{cls.__module__}.{cls.__name__}.{test._testMethodName}"


def uses_pg(test) -> bool:
    return bool(getattr(type(test), "uses_pg", False) or getattr(getattr(test, test._testMethodName, None), "uses_pg", False))


def load_failed(test) -> bool:
    """시험 파일을 불러오지 못했을 때 unittest 가 넣어 주는 실패 시험(_FailedTest)인가."""
    return type(test).__name__ == "_FailedTest" or type(test).__module__ == "unittest.loader"


def kind_of(test) -> str:
    if load_failed(test):
        return "불러오기 실패"
    module, cls, method = _names(test)
    if method in KIND_OVERRIDES:
        return KIND_OVERRIDES[method]
    if cls in KIND_OVERRIDES:
        return KIND_OVERRIDES[cls]
    if uses_pg(test) and MODULE_KINDS.get(module) != CONCURRENCY:
        return PG
    return MODULE_KINDS.get(module, "분류 안 됨")


def is_slow(test) -> bool:
    module, cls, method = _names(test)
    return uses_pg(test) or module in SLOW or cls in SLOW or method in SLOW


def tier(test) -> str:
    """unit, api, slow 중 하나. fast 묶음 = unit + api.
    파일 기본 종류가 PostgreSQL·동시성·계약인 파일의 시험은 표시가 없어도 slow 다. unit 명령은 단위·응용 파일만 불러오므로,
    여기서 unit 으로 셀 수 있는 시험이 unit 명령에서 빠지는 일이 없게 같은 기준을 쓴다(12단계 교차검토)."""
    module_kind = MODULE_KINDS.get(_names(test)[0], "분류 안 됨")
    if is_slow(test) or module_kind in (PG, REDIS, CONCURRENCY, CONTRACT):
        return "slow"
    return "api" if module_kind == API else "unit"


def load_all(only_kinds: tuple[str, ...] | None = None) -> list:
    """시험 파일(test_*.py)을 불러온다. only_kinds 를 주면 모듈 기본 종류가 그 안에 있는 파일과, 표에 없는 새 파일만 불러온다.
    unit 묶음은 계약 시험 파일(jsonschema 문법 준비에 수 초)을 불러오지 않아 시작이 빨라진다.
    불러오기에 실패한 파일은 unittest 가 실패한 시험(_FailedTest)으로 넣어 준다. 그것도 그대로 돌려 실패가 보이게 한다."""
    from pathlib import Path
    names = sorted(f.stem for f in Path(__file__).resolve().parent.glob("test_*.py"))
    if only_kinds is not None:
        names = [n for n in names if MODULE_KINDS.get(n, "분류 안 됨") in (*only_kinds, "분류 안 됨")]
    return list(_iter_tests(unittest.defaultTestLoader.loadTestsFromNames(names)))


def select(tests: list, which: str) -> unittest.TestSuite:
    """묶음에 들어갈 시험. 불러오기에 실패한 파일(_FailedTest)은 어느 묶음에서든 실패로 드러나게 늘 넣는다."""
    wanted = {"unit": {"unit"}, "fast": {"unit", "api"}, "slow": {"slow"}, "all": {"unit", "api", "slow"}}[which]
    tests = [t for t in tests if load_failed(t) or tier(t) in wanted]
    return unittest.TestSuite(tests)


def inventory(tests: list) -> dict:
    """{종류: Counter(unit=…, api=…, slow=…)}. 시험(메서드) 하나를 1로 센다. subTest 는 따로 세지 않는다."""
    table = {}
    for t in tests:
        table.setdefault(kind_of(t), Counter())[tier(t)] += 1
    return table


def print_inventory(table: dict) -> None:
    print(f"{'종류':<22}{'unit':>6}{'api':>6}{'slow':>6}{'합계':>6}")
    total = Counter()
    for kind in (*KINDS, *sorted(k for k in table if k not in KINDS)):
        c = table.get(kind, Counter())
        total.update(c)
        print(f"{kind:<22}{c['unit']:>6}{c['api']:>6}{c['slow']:>6}{sum(c.values()):>6}")
    print(f"{'합계':<22}{total['unit']:>6}{total['api']:>6}{total['slow']:>6}{sum(total.values()):>6}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="시험을 묶음으로 나눠 돌린다")
    parser.add_argument("which", choices=("unit", "fast", "slow", "all", "inventory"))
    parser.add_argument("-v", "--verbose", action="store_true")
    parser.add_argument("--durations", type=int, default=None)
    parser.add_argument("--exclude", default="", help="쉼표로 나눈 시험 이름 앞부분. 맞는 시험을 뺀다(실험 3: 빈 곳 채우기 전 coverage)")
    args = parser.parse_args(argv)
    tests = load_all((UNIT, APP)) if args.which == "unit" else load_all()
    if args.which == "inventory":
        print_inventory(inventory(tests))
        return 0
    excluded = tuple(x for x in args.exclude.split(",") if x)
    if excluded:
        tests = [t for t in tests if not _names(t)[2].startswith(excluded)]
    runner = unittest.TextTestRunner(verbosity=2 if args.verbose else 1, durations=args.durations)
    result = runner.run(select(tests, args.which))
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
