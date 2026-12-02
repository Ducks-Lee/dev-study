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
   - 408(요청 시간 초과) → GatewayNotSent. 서버가 요청을 끝까지 받지 못했다는 뜻이라(RFC 9110 15.5.9) 처리하지 않았다
   - 429 → GatewayBusy(Retry-After 를 초로 바꿔 담는다. 초와 HTTP 날짜 세 가지 형식을 읽는다)
   - 409 → GatewayAmbiguous. Stripe 문서는 409 의 원인으로 "같은 멱등 키의 다른 요청이 아직 실행 중"을 든다. 이 예제의 가짜 결제
     서비스는 409 를 내지 않는다. 다른 뜻의 409 일 수도 있지만, 처리됐는지 모르므로 결과 모름으로 둔다(가장 조심스러운 쪽)
   - 그 밖의 4xx → GatewayRejected
   - 응답 시간 초과, 응답 전에 연결이 끊김, 쓰기 도중 실패, 응답 본문 압축 해제 실패, 그 밖의 전송 오류, 5xx,
     성공(200, 201)이 아닌 그 밖의 응답(3xx 등), 읽을 수 없거나 보낸 값(금액, 참조값)과 다른 성공 본문,
     결제 번호(id)가 문자열이 아니거나 정한 모양(영문·숫자·_·-, 1–64글자)이 아닌 성공 본문(null, 이메일, 제어 문자 등),
     status 가 succeeded 가 아닌 성공 본문 → GatewayAmbiguous(결과를 모름)
   이 분류는 이 예제의 가짜 결제 서비스가 지키는 약속이다. 실제 결제 서비스에 붙일 때는 그 서비스의 문서대로 다시 정한다

12단계: 보내는 요청마다 지금 문맥의 요청 추적 번호를 X-Request-ID 헤더로 싣고(결제 서비스의 로그와 이어 볼 수 있게),
호출 한 번마다 로그 한 줄(library.gateway)을 남긴다: 메서드, 경로, 상태 코드 또는 실패 종류, 걸린 시간.
멱등 키 원문, 요청·응답 본문은 남기지 않는다.

재시도는 하지 않는다. 재시도는 응용 계층(payment_service.py) 한 곳에서만 한다. httpx 의 transport 재시도(retries=)도 켜지 않는다.
"""

import logging
from http.cookiejar import CookieJar, DefaultCookiePolicy
import math
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx

from . import request_context
from .ports import Charge, GatewayAmbiguous, GatewayBusy, GatewayNotSent, GatewayRejected

# 아주 큰 Retry-After 를 이 값(30일)으로 줄인다. 계산 중 넘침(무한대)과 DB 시각 계산의 범위를 넘지 않게 하려는 상한이다.
# 결제 서비스가 30일보다 긴 값을 주면, 30일 뒤에 같은 키로 다시 온 요청은 결제 서비스가 정한 시각보다 일찍 보낸다(이 예제의 한계)
MAX_RETRY_AFTER = 30 * 86400.0
log = logging.getLogger("library.gateway")
# 결제 번호: 영문이나 숫자로 시작하고 영문, 숫자, _ - 만 쓰는 1–64글자(Stripe 의 ch_… 같은 모양).
# 12단계 2회차 교차검토 전에는 보이는 ASCII 1–255글자를 받아서, 이메일 같은 값도 201 응답의 charge_id 와 로그에 그대로 실렸다.
# 모양이 다르면 결제 서비스의 본문을 읽지 못한 것으로 본다(결제는 됐을 수 있어 결과 모름 → 대조 작업, 계속 읽지 못하면 사람 확인)
CHARGE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")


def _no_cookies() -> CookieJar:
    return CookieJar(policy=DefaultCookiePolicy(allowed_domains=[]))


def _cap(configured: float | None, remaining: float) -> float | None:
    """설정한 시간 제한과 남은 시간 중 작은 값. 둘 다 끝이 없으면 None(httpx 에서 None 은 시간 제한 없음)."""
    if configured is None and math.isinf(remaining):
        return None
    if configured is None:
        return max(remaining, 0.001)
    return max(min(configured, remaining), 0.001)


def retry_after_seconds(value: str | None, now: datetime | None = None) -> float | None:
    """Retry-After 는 초(0 이상의 정수) 또는 HTTP 날짜다(RFC 9110 10.2.3). 둘 다 "지금부터 몇 초"로 바꾼다.
    읽을 수 없으면 None(응용 계층이 정한 간격만 기다린다). 지난 날짜는 0초.
    - 초는 ASCII 숫자만 받는다. str.isdigit() 는 '²' 같은 비 ASCII 숫자도 참이라 float() 에서 오류가 났다(2회차 교차검토)
    - HTTP 날짜는 RFC 9110 5.6.7 의 세 형식(IMF-fixdate, RFC 850, asctime)을 읽는다. asctime 에는 시간대가 없지만
      HTTP 날짜는 늘 UTC(GMT)라서 UTC 로 본다"""
    if value is None:
        return None
    value = value.strip()
    if re.fullmatch(r"[0-9]+", value):  # 아주 긴 숫자는 float 에서 무한대가 되고 아래에서 상한으로 줄인다
        seconds = float(value)
    else:
        try:
            when = parsedate_to_datetime(value)
        except (TypeError, ValueError, IndexError, OverflowError):
            return None
        if when is None:
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        try:
            seconds = (when - (now or datetime.now(timezone.utc))).total_seconds()
        except OverflowError:
            return None
    if not math.isfinite(seconds):
        return MAX_RETRY_AFTER  # 아주 긴 숫자(float 로 무한대). 일찍 보내지 않게 상한으로 둔다
    return min(max(seconds, 0.0), MAX_RETRY_AFTER)


class HttpPaymentGateway:
    def __init__(self, base_url: str, connect: float | None = 1.0, read: float | None = 2.0, write: float | None = 2.0,
                 pool: float | None = 1.0, max_connections: int = 50, transport: httpx.BaseTransport | None = None):
        self.connect, self.read, self.write, self.pool = connect, read, write, pool
        # 쿠키를 저장하지도 보내지도 않는다. 결제 서비스가 준 Set-Cookie 가 다음 호출(다른 사용자의 결제일 수 있다)에 실리지 않게
        # 모든 도메인을 거절하는 쿠키 정책을 쓴다(12단계 2회차 교차검토). 연결 묶음은 그대로 다시 쓴다
        self.client = httpx.Client(base_url=base_url, transport=transport, cookies=_no_cookies(),
                                   limits=httpx.Limits(max_connections=max_connections, max_keepalive_connections=10))
        self.calls = 0  # 보낸 HTTP 요청 수(실험에서 센다)

    def close(self) -> None:
        self.client.close()

    def _timeout(self, remaining: float) -> httpx.Timeout:
        return httpx.Timeout(connect=_cap(self.connect, remaining), read=_cap(self.read, remaining),
                             write=_cap(self.write, remaining), pool=_cap(self.pool, remaining))

    def _send(self, method: str, url: str, remaining: float, **kwargs) -> httpx.Response:
        self.calls += 1
        request_id = request_context.current()
        if request_id is not None:
            kwargs["headers"] = {**kwargs.get("headers", {}), request_context.HEADER: request_id}
        started = time.perf_counter()
        try:
            res = self.client.request(method, url, timeout=self._timeout(remaining), **kwargs)
        except httpx.HTTPError as e:
            log.warning("결제 서비스 호출 실패", extra={"method": method, "path": url, "error": type(e).__name__,
                                                   "duration_ms": round((time.perf_counter() - started) * 1000, 2)})
            self._raise_for_transport(e)
        log.log(logging.INFO if res.status_code < 500 else logging.WARNING, "결제 서비스 호출",
                extra={"method": method, "path": url, "status": res.status_code,
                       "duration_ms": round((time.perf_counter() - started) * 1000, 2)})
        return res

    @staticmethod
    def _raise_for_transport(error: httpx.HTTPError):
        """httpx 예외를 도메인 예외로 바꿔 던진다."""
        try:
            raise error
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
        if status == 408:
            raise GatewayNotSent("결제 서비스가 408(요청을 끝까지 받지 못함)로 답했다")
        if status == 429:
            raise GatewayBusy("결제 서비스가 429(요청이 너무 많음)로 답했다", retry_after_seconds(res.headers.get("retry-after")))
        if status == 409:
            raise GatewayAmbiguous("결제 서비스가 409 로 답했다(같은 멱등 키의 앞 요청이 처리 중일 수 있다. 처리됐는지 모름)")
        if 400 <= status < 500:
            raise GatewayRejected(f"결제 서비스가 {status} 응답으로 거절했다", status)
        if status not in (200, 201):
            raise GatewayAmbiguous(f"결제 서비스가 {status} 응답을 줬다(성공 응답이 아니라 처리됐는지 모름)")
        charge = _charge_of(res, "결제")
        if charge.amount != amount or charge.reference != reference:
            # 결제 서비스가 준 참조값(남의 문자열)은 메시지에 넣지 않는다. 이 메시지는 로그, 결제의 failure_reason,
            # 202 응답 본문까지 가므로 줄바꿈이나 비밀 값이 그대로 퍼질 수 있다(12단계 교차검토). 금액은 정수라 그대로 둔다
            same_ref = "같음" if charge.reference == reference else f"다름, 받은 길이 {len(charge.reference)}"
            raise GatewayAmbiguous(f"결제 서비스의 성공 응답이 보낸 값과 다르다(금액 {charge.amount}, 참조값 {same_ref})")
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
        for item in found:  # 목록이 비어 있지 않아도 참조값이 같은 결제가 없으면 "없음"이다
            charge = _parse_charge(item, "결제 조회")
            if charge.reference == reference:
                return charge
        return None


def _parse_charge(item: object, what: str) -> Charge:
    """결제 본문 하나를 읽는다. 값의 모양이 약속과 다르면 GatewayAmbiguous. 예전에는 id 가 null 이면 문자열 "None" 으로 저장했고,
    단독 서로게이트나 NUL 이 든 id 는 저장이나 응답 직렬화에서 500 이 났다(2회차 교차검토)."""
    try:
        if not isinstance(item, dict):
            raise TypeError("결제 본문이 객체가 아니다")
        amount, charge_id, reference = item["amount"], item["id"], item["reference"]
        if isinstance(amount, bool) or not isinstance(amount, int):
            raise TypeError("amount 가 정수가 아니다")
        if not isinstance(charge_id, str) or not CHARGE_ID.fullmatch(charge_id):
            raise ValueError("id 가 정한 모양(영문·숫자·_·-, 1–64글자)이 아니다")
        if not isinstance(reference, str):
            raise TypeError("reference 가 문자열이 아니다")
        if item.get("status", "succeeded") != "succeeded":
            raise ValueError("status 가 succeeded 가 아니다")
        return Charge(charge_id, amount, reference)
    except (KeyError, TypeError, ValueError, OverflowError) as e:
        raise GatewayAmbiguous(f"{what} 응답 본문을 읽지 못했다({e})") from e


def _charge_of(res: httpx.Response, what: str) -> Charge:
    try:
        body = res.json()
    except (ValueError, OverflowError) as e:
        raise GatewayAmbiguous(f"{what} 응답 본문을 읽지 못했다") from e
    return _parse_charge(body, what)
