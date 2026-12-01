"""대조 작업(reconcile)을 한 번 돌린다(10단계). 운영이라면 몇 분마다 따로 도는 작업(cron, 작업 큐)으로 둔다.

하는 일
1. 결제 상태가 unknown 이거나 processing 인 채로 BOOKS_RECONCILE_MIN_AGE 초(기본 30)보다 오래된 결제를, 오래 안 본 것부터 100개 고른다
2. 결제 서비스에 우리 참조값(pay_<결제 번호>_<결제 서비스 키>)으로 결제가 있는지 묻는다
   - 참조값과 금액이 맞는 결제가 있으면 succeeded 로 바꾼다
   - 참조값은 맞는데 금액이 다르면 review(사람 확인)로 보낸다(mismatched)
   - 찾지 못하면 unknown 으로 둔다(not_found. 늦게 도착할 수 있다). 오래된 processing 은 unknown 으로 바꾼다.
     조회 결과에 다른 참조값의 결제만 있어도 "찾지 못함"이다
   - 묻지 못하면(errors) 다음에 다시 본다. 오래된 processing 은 unknown 으로 바꾼다. 같은 결제를 10번 묻지 못하면 review 로 보낸다
3. 보관 시간(BOOKS_IDEMPOTENCY_TTL)이 지난 멱등 키 중 결제가 끝난(succeeded, failed) 것을 지운다

서버와 같은 환경 변수(BOOKS_DATABASE_URL, BOOKS_PAYMENT_URL 등)를 읽는다. 계층으로는 표현 계층(명령줄 입구)이다.

12단계: 요청이 없는 작업이라, 실행 한 번에 추적 번호 하나(reconcile-<UUID>)를 만들어 문맥에 넣는다. 그래서 이 실행이 남긴
로그 줄과 결제 서비스에 보낸 조회(X-Request-ID 헤더)가 모두 같은 번호로 묶인다. 결제 하나의 기록은 payment_id 로 이어 찾는다
(결제 요청을 받은 요청의 로그에도 payment_id 가 있다). 로그는 JSON 한 줄씩 표준 오류(stderr)에 쓴다.
BOOKS_LOG_LEVEL(기본 INFO)로 수준을 고른다.

실행 (s12_tests_logging 폴더에서): python reconcile.py
"""

import json
import os
import uuid

from layered import logging_setup, main, request_context


def run() -> dict:
    with request_context.bound(f"reconcile-{uuid.uuid4()}"):
        return _run()


def _run() -> dict:
    services = main.build_services_from_env()
    try:
        report = services.payments.reconcile(services.reconcile_min_age)
        purged = services.payments.purge_keys(services.idempotency_ttl)
        return {"checked": report.checked, "succeeded": report.succeeded, "not_found": report.not_found,
                "mismatched": report.mismatched, "errors": report.errors, "review": report.review, "purged_keys": purged}
    finally:
        services.payments.gateway.close()
        if hasattr(services.library.repo, "close"):
            services.library.repo.close()


if __name__ == "__main__":
    logging_setup.configure(os.environ.get("BOOKS_LOG_LEVEL", "INFO"))
    print(json.dumps(run(), ensure_ascii=False))
