"""대조 작업(reconcile)을 한 번 돌린다(10단계). 운영이라면 몇 분마다 따로 도는 작업(cron, 작업 큐)으로 둔다.

하는 일
1. 결제 상태가 unknown 이거나 processing 인 채로 BOOKS_RECONCILE_MIN_AGE 초(기본 30)보다 오래된 결제를 찾는다
2. 결제 서비스에 우리 결제 번호(pay_<번호>)로 결제가 있는지 묻는다
   - 있으면 succeeded 로 바꾼다
   - 없으면 requested 로 바꾼다(돈이 나가지 않음. 같은 Idempotency-Key 로 다시 보내면 같은 결제로 이어서 시도한다)
   - 묻지 못하면 그대로 두고 다음에 다시 본다
3. 보관 시간(BOOKS_IDEMPOTENCY_TTL)이 지난 멱등 키를 지운다

서버와 같은 환경 변수(BOOKS_DATABASE_URL, BOOKS_PAYMENT_URL 등)를 읽는다. 계층으로는 표현 계층(명령줄 입구)이다.

실행 (s10_resilience 폴더에서): python reconcile.py
"""

import json

from layered import main


def run() -> dict:
    services = main.build_services_from_env()
    try:
        report = services.payments.reconcile(services.reconcile_min_age)
        purged = services.payments.purge_keys(services.idempotency_ttl)
        return {"checked": report.checked, "succeeded": report.succeeded, "not_found": report.not_found,
                "mismatched": report.mismatched, "errors": report.errors, "purged_keys": purged}
    finally:
        services.payments.gateway.close()
        if hasattr(services.library.repo, "close"):
            services.library.repo.close()


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False))
