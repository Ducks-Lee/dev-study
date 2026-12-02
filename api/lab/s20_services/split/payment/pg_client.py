"""결제 대행사 클라이언트(인프라, httpx). 실습에서는 fake_pg.py 를 부른다. 실제 대행사에는 보내지 않는다.

재시도는 여기서 하지 않는다(응용 계층 service.py 한 곳에서만). httpx 의 자동 재시도도 켜지 않는다.
"""

import httpx

from .ports import PgDeclined, PgUnavailable


class HttpPg:
    def __init__(self, base_url: str, client: httpx.Client | None = None):
        self.base_url = base_url.rstrip("/")
        self.client = client or httpx.Client(timeout=None)

    def charge(self, key: str, amount: int, timeout: float | None) -> str:
        try:
            res = self.client.post(f"{self.base_url}/v1/charges", json={"amount": amount},
                                   headers={"Idempotency-Key": key}, timeout=httpx.Timeout(timeout))
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as e:
            raise PgUnavailable(type(e).__name__, sent=False) from None
        except httpx.HTTPError as e:
            raise PgUnavailable(type(e).__name__, sent=True) from None
        if res.status_code in (200, 201):
            try:
                body = res.json()
            except ValueError:
                raise PgUnavailable("성공 본문을 읽지 못함", sent=True) from None     # 결제됐을 수 있다(결과 모름)
            if not isinstance(body, dict) or not isinstance(body.get("id"), str):
                raise PgUnavailable("이상한 성공 본문", sent=True)
            return body["id"]
        if res.status_code == 402:
            raise PgDeclined("거절")
        raise PgUnavailable(f"HTTP {res.status_code}", sent=res.status_code >= 500)
