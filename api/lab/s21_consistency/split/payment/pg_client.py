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
            raise PgDeclined("거절")       # 21단계: 닫힌 키(voided)에 온 결제도 402 로 거절된다
        raise PgUnavailable(f"HTTP {res.status_code}", sent=res.status_code >= 500)

    # --- 21단계 ---
    def lookup(self, key: str, timeout: float | None) -> tuple[str, str | None] | None:
        try:
            res = self.client.get(f"{self.base_url}/v1/charges/{key}", timeout=httpx.Timeout(timeout))
        except httpx.HTTPError as e:
            raise PgUnavailable(type(e).__name__, sent=False) from None
        if res.status_code == 404:
            return None
        if res.status_code != 200:
            raise PgUnavailable(f"HTTP {res.status_code}", sent=False)
        body = _body(res)
        return str(body.get("status")), body.get("id")

    def void(self, key: str, timeout: float | None) -> tuple[str, str | None]:
        try:
            res = self.client.post(f"{self.base_url}/v1/charges/{key}/void", timeout=httpx.Timeout(timeout))
        except httpx.HTTPError as e:
            raise PgUnavailable(type(e).__name__, sent=True) from None
        if res.status_code != 200:
            raise PgUnavailable(f"HTTP {res.status_code}", sent=True)
        body = _body(res)
        status = body.get("status")
        if status not in ("voided", "succeeded", "declined", "refunded"):
            raise PgUnavailable(f"이상한 닫기 응답: {status}", sent=True)
        return ("succeeded" if status == "refunded" else status), body.get("id")

    def refund(self, key: str, timeout: float | None) -> str:
        try:
            res = self.client.post(f"{self.base_url}/v1/charges/{key}/refund", headers={"Idempotency-Key": f"refund-{key}"},
                                   timeout=httpx.Timeout(timeout))
        except httpx.HTTPError as e:
            raise PgUnavailable(type(e).__name__, sent=True) from None
        if res.status_code == 200:
            return "refunded"
        if res.status_code == 404:
            return "not_charged"
        raise PgUnavailable(f"HTTP {res.status_code}", sent=True)


def _body(res: httpx.Response) -> dict:
    try:
        body = res.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}
