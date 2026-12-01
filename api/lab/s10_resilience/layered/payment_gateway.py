"""10단계 인프라 계층: 결제 서비스를 HTTP(httpx)로 부른다. 도메인이 정한 약속(ports.PaymentGateway)을 구현한다.

이 파일이 하는 일은 두 가지다.
1. 한 번의 HTTP 요청에 시간 제한을 건다. httpx 의 시간 제한은 네 가지다(httpx 공식 문서 "Timeouts")
   - connect: 연결을 맺을 때까지 기다리는 최대 시간
   - read:    받을 데이터 한 덩어리를 기다리는 최대 시간. 응답 전체가 아니라 "덩어리 사이"의 시간이다.
              그래서 상대가 조금씩 끊어 보내면 read 를 지키면서도 전체 시간이 길어질 수 있다. 전체 마감은 응용 계층이 따로 지킨다
   - write:   보낼 데이터 한 덩어리를 보내는 최대 시간
   - pool:    연결 묶음에서 연결을 빌릴 때까지 기다리는 최대 시간
   각 값은 설정값과 "전체 마감까지 남은 시간" 중 작은 값을 쓴다. 설정이 None(실험의 시간 제한 없음)이면 그 항목은 끝없이 기다린다
2. 실패를 "처리됐을 수 있는가"로 나눠 도메인 예외로 바꾼다(ports.py)
   - 연결 실패, 연결 시간 초과, 연결 묶음 대기 시간 초과 → GatewayNotSent(보내지 못함)
   - 429 → GatewayBusy(Retry-After 를 초로 바꿔 담는다. 초와 HTTP 날짜 둘 다 읽는다)
   - 409 → GatewayAmbiguous. 이 예제는 Stripe 문서처럼 "같은 멱등 키의 앞 요청이 아직 처리 중"으로 읽는다. 처리됐을 수 있다
   - 그 밖의 4xx → GatewayRejected
   - 응답 시간 초과, 응답 전에 연결이 끊김, 쓰기 도중 실패, 응답 본문 압축 해제 실패, 그 밖의 전송 오류, 5xx,
     성공(200, 201)이 아닌 그 밖의 응답(3xx 등), 읽을 수 없거나 보낸 값(금액, 참조값)과 다른 성공 본문 → GatewayAmbiguous(결과를 모름)
   이 분류는 이 예제의 가짜 결제 서비스가 지키는 약속이다. 실제 결제 서비스에 붙일 때는 그 서비스의 문서대로 다시 정한다

재시도는 하지 않는다. 재시도는 응용 계층(payment_service.py) 한 곳에서만 한다. httpx 의 transport 재시도(retries=)도 켜지 않는다.
"""

import math
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx

from .ports import Charge, GatewayAmbiguous, GatewayBusy, GatewayNotSent, GatewayRejected

# 아주 큰 Retry-After 를 이 값으로 줄인다. 줄여도 전체 마감보다 훨씬 길어서, 응용 계층은 일찍 보내지 않고 이번 결제를 끝낸다
# (줄인 값으로 더 일찍 보내는 일은 생기지 않는다). 계산 중 넘침(무한대)을 막으려는 상한이다
MAX_RETRY_AFTER = 86400.0


def _cap(configured: float | None, remaining: float) -> float | None:
    """설정한 시간 제한과 남은 시간 중 작은 값. 둘 다 끝이 없으면 None(httpx 에서 None 은 시간 제한 없음)."""
    if configured is None and math.isinf(remaining):
        return None
    if configured is None:
        return max(remaining, 0.001)
    return max(min(configured, remaining), 0.001)


def retry_after_seconds(value: str | None, now: datetime | None = None) -> float | None:
    """Retry-After 는 초(0 이상의 정수) 또는 HTTP 날짜다(RFC 9110 10.2.3). 둘 다 "지금부터 몇 초"로 바꾼다.
    읽을 수 없으면 None(응용 계층이 정한 간격만 기다린다). 지난 날짜는 0초."""
    if value is None:
        return None
    value = value.strip()
    if value.isdigit():
        seconds = float(value)
    else:
        try:
            when = parsedate_to_datetime(value)
        except (TypeError, ValueError, IndexError, OverflowError):
            return None
        if when is None or when.tzinfo is None:
            return None
        seconds = (when - (now or datetime.now(timezone.utc))).total_seconds()
    if not math.isfinite(seconds):
        return MAX_RETRY_AFTER  # 아주 긴 숫자(float 로 무한대). 일찍 보내지 않게 상한으로 둔다
    return min(max(seconds, 0.0), MAX_RETRY_AFTER)


class HttpPaymentGateway:
    def __init__(self, base_url: str, connect: float | None = 1.0, read: float | None = 2.0, write: float | None = 2.0,
                 pool: float | None = 1.0, max_connections: int = 50, transport: httpx.BaseTransport | None = None):
        self.connect, self.read, self.write, self.pool = connect, read, write, pool
        self.client = httpx.Client(base_url=base_url, transport=transport,
                                   limits=httpx.Limits(max_connections=max_connections, max_keepalive_connections=10))
        self.calls = 0  # 보낸 HTTP 요청 수(실험에서 센다)

    def close(self) -> None:
        self.client.close()

    def _timeout(self, remaining: float) -> httpx.Timeout:
        return httpx.Timeout(connect=_cap(self.connect, remaining), read=_cap(self.read, remaining),
                             write=_cap(self.write, remaining), pool=_cap(self.pool, remaining))

    def _send(self, method: str, url: str, remaining: float, **kwargs) -> httpx.Response:
        self.calls += 1
        try:
            return self.client.request(method, url, timeout=self._timeout(remaining), **kwargs)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as e:
            raise GatewayNotSent(f"{type(e).__name__}: 결제 서비스에 연결하지 못했다") from e
        except (httpx.ReadTimeout, httpx.WriteTimeout) as e:
            raise GatewayAmbiguous(f"{type(e).__name__}: 보낸 뒤 응답을 기다리다 시간이 다 됐다") from e
        except httpx.RemoteProtocolError as e:
            raise GatewayAmbiguous("RemoteProtocolError: 응답을 받기 전에 연결이 끊겼다") from e
        except httpx.TransportError as e:
            raise GatewayAmbiguous(f"{type(e).__name__}: 보내거나 받는 도중 실패했다") from e
        except httpx.DecodingError as e:  # 응답은 왔지만 압축(gzip 등)을 풀지 못했다. 결제 서비스는 처리했을 수 있다
            raise GatewayAmbiguous("DecodingError: 응답 본문의 압축을 풀지 못했다") from e
        except httpx.HTTPError as e:      # 위에 없는 httpx 오류(이 예제에서는 나지 않음). 보낸 뒤일 수 있어 결과 모름으로 둔다
            raise GatewayAmbiguous(f"{type(e).__name__}: 결제 서비스와 주고받는 도중 실패했다") from e

    def charge(self, amount: int, reference: str, idempotency_key: str | None, timeout: float) -> Charge:
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else {}
        res = self._send("POST", "/v1/charges", timeout, json={"amount": amount, "reference": reference}, headers=headers)
        status = res.status_code
        if status == 429:
            raise GatewayBusy("결제 서비스가 429(요청이 너무 많음)로 답했다", retry_after_seconds(res.headers.get("retry-after")))
        if status == 409:
            raise GatewayAmbiguous("결제 서비스가 409 로 답했다(같은 멱등 키의 앞 요청이 아직 처리 중, 처리됐는지 모름)")
        if 400 <= status < 500:
            raise GatewayRejected(f"결제 서비스가 {status} 응답으로 거절했다", status)
        if status not in (200, 201):
            raise GatewayAmbiguous(f"결제 서비스가 {status} 응답을 줬다(성공 응답이 아니라 처리됐는지 모름)")
        charge = _charge_of(res, "결제")
        if charge.amount != amount or charge.reference != reference:
            raise GatewayAmbiguous(f"결제 서비스의 성공 응답이 보낸 값과 다르다(금액 {charge.amount}, 참조값 {charge.reference})")
        return charge

    def find_charge(self, reference: str, timeout: float) -> Charge | None:
        """참조값이 같은 결제를 찾는다. {"data": []} 만 "없음"이다. data 가 목록이 아니면(null 포함) 읽지 못한 응답으로 본다."""
        res = self._send("GET", "/v1/charges", timeout, params={"reference": reference})
        if res.status_code != 200:
            raise GatewayAmbiguous(f"결제 조회가 {res.status_code} 응답으로 끝났다")
        try:
            found = res.json()["data"]
        except (ValueError, KeyError, TypeError) as e:
            raise GatewayAmbiguous("결제 조회 응답 본문을 읽지 못했다") from e
        if not isinstance(found, list):
            raise GatewayAmbiguous("결제 조회 응답의 data 가 목록이 아니다")
        for item in found:
            charge = _parse_charge(item, "결제 조회")
            if charge.reference == reference:
                return charge
        return None


def _parse_charge(item: object, what: str) -> Charge:
    try:
        amount = item["amount"]
        if isinstance(amount, bool) or not isinstance(amount, int):
            raise TypeError("amount 가 정수가 아니다")
        return Charge(str(item["id"]), amount, str(item["reference"]))
    except (KeyError, TypeError, ValueError, OverflowError) as e:
        raise GatewayAmbiguous(f"{what} 응답 본문을 읽지 못했다") from e


def _charge_of(res: httpx.Response, what: str) -> Charge:
    try:
        body = res.json()
    except (ValueError, OverflowError) as e:
        raise GatewayAmbiguous(f"{what} 응답 본문을 읽지 못했다") from e
    return _parse_charge(body, what)
