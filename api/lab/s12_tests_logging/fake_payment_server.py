"""가짜 결제 서비스(10단계 실험과 시험용). 실제 결제 서비스에 요청을 보내지 않으려고, 내 컴퓨터에서 도는 작은 HTTP 서버로 흉내 낸다.

이 서버는 이 예제의 서비스 코드(layered)가 아니다. "남이 운영하는 외부 서비스"의 역할이다. 표준 라이브러리(http.server)만 쓴다.

주소
- POST /v1/charges          본문 {"amount": 정수, "reference": "pay_1"}, 헤더 Idempotency-Key(선택) → 201 {"id", "amount", "reference", "status"}
                            같은 키와 같은 본문이면 저장한 응답을 그대로 다시 준다(결제를 새로 만들지 않음). 같은 키에 다른 본문이면 422
- GET  /v1/charges?reference=pay_1   → 200 {"data": [결제…]}  (대조 작업이 쓴다)
- GET  /_control/state      → 지금 설정, 결제 수, 받은 결제 요청 수
- GET  /_control/seen       → 받은 /v1/ 요청마다 (메서드, 경로, X-Request-ID 헤더, 적용한 모드). 12단계: 추적 번호가 전달됐는지 본다
- POST /_control/config     본문 {"mode", "delay", "fail_times", "retry_after"} 중 바꿀 것만
- POST /_control/reset      결제 기록과 설정을 처음으로 되돌리고, 멈춰 있는 요청(hang)을 풀어 준다
- POST /_control/release    멈춰 있는 요청(hang)을 풀어 준다

장애 모드(mode). 결제 요청(POST /v1/charges)에만 적용된다. fail_times 가 0보다 크면 그 횟수만큼만 적용하고, 그 뒤로는 정상이다.
fail_times 가 -1 이면 늘 적용한다.
- normal:            정상
- slow:              delay 초 기다린 뒤 결제하고 답한다(결제는 늦게라도 된다. 우리 쪽이 먼저 포기해도 결제는 남는다)
- hang:              연결은 받고 답하지 않는다. 풀어 줄 때(release, reset)까지 기다린 뒤 답 없이 연결을 닫는다. 결제하지 않는다
- drop_after_charge: 결제를 기록한 뒤 답 없이 연결을 닫는다(처리했는데 응답이 사라짐)
- error_500:         500 으로 답한다. 결제하지 않는다
- rate_429:          429 와 Retry-After(retry_after 초)로 답한다. 결제하지 않는다
- drip:              결제하고, 응답 본문을 한 바이트씩 delay 초 간격으로 보낸다. 덩어리 사이 간격이 클라이언트의 read 시간 제한보다
                     짧으면 시간 초과가 나지 않고 전체 시간만 길어진다(httpx 의 read 는 "덩어리 사이" 시간이라서)

실행: python fake_payment_server.py --port 8177
"""

import argparse
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

MODES = ("normal", "slow", "hang", "drop_after_charge", "error_500", "rate_429", "drip")
HANG_LIMIT = 600.0  # hang 요청이 풀리지 않아도 이 초가 지나면 스스로 끝낸다(서버가 영영 안 꺼지는 일을 막는다)


class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.release = threading.Event()
        self.reset()

    def reset(self):
        with self.lock:
            self.mode, self.delay, self.fail_times, self.retry_after = "normal", 0.0, -1, 1
            self.charges: list[dict] = []
            self.by_key: dict[str, tuple[str, dict]] = {}   # 키 → (본문 지문, 응답 본문)
            self.attempts = 0
            self.seen: list[dict] = []
            old, self.release = self.release, threading.Event()
        old.set()

    def take_failure(self) -> str:
        """이번 결제 요청에 적용할 모드. fail_times 를 하나 줄인다."""
        with self.lock:
            self.attempts += 1
            if self.mode == "normal" or self.fail_times == 0:
                return "normal"
            if self.fail_times > 0:
                self.fail_times -= 1
            return self.mode

    def record(self, amount: int, reference: str, key: str | None, fingerprint: str) -> tuple[int, dict]:
        with self.lock:
            if key is not None and key in self.by_key:
                saved_fp, saved = self.by_key[key]
                if saved_fp != fingerprint:
                    return 422, {"error": "idempotency_key_reused"}
                return 201, saved
            charge = {"id": f"ch_{len(self.charges) + 1}", "amount": amount, "reference": reference, "status": "succeeded"}
            self.charges.append(charge)
            if key is not None:
                self.by_key[key] = (fingerprint, charge)
            return 201, charge


def make_handler(state: State):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):  # 실험 출력을 어지럽히지 않게 접속 기록을 끈다
            pass

        def _json(self, status: int, body: dict, headers: dict | None = None):
            data = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            try:
                self.wfile.write(data)
            except (ConnectionError, OSError):
                pass  # 클라이언트가 먼저 포기하고 연결을 닫았다(slow 모드에서 흔하다). 결제 기록은 이미 남았다

        def _body(self) -> dict | None:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            try:
                value = json.loads(raw or b"{}")
            except ValueError:
                return None
            return value if isinstance(value, dict) else None

        def _drop(self):
            """답 없이 연결을 닫는다. 클라이언트(httpx)는 RemoteProtocolError 를 받는다."""
            self.close_connection = True

        def _note(self, mode: str | None = None):
            """12단계: 받은 요청의 추적 번호를 적어 둔다(남의 서비스 쪽 로그 역할)."""
            with state.lock:
                state.seen.append({"method": self.command, "path": urlsplit(self.path).path,
                                   "request_id": self.headers.get("X-Request-ID"), "mode": mode})

        def do_GET(self):
            url = urlsplit(self.path)
            if url.path == "/_control/seen":
                with state.lock:
                    return self._json(200, {"seen": list(state.seen)})
            if url.path == "/v1/charges":
                self._note()
                ref = parse_qs(url.query).get("reference", [None])[0]
                with state.lock:
                    found = [c for c in state.charges if c["reference"] == ref]
                return self._json(200, {"data": found})
            if url.path == "/_control/state":
                with state.lock:
                    return self._json(200, {"mode": state.mode, "delay": state.delay, "fail_times": state.fail_times,
                                            "charges": len(state.charges), "attempts": state.attempts,
                                            "references": [c["reference"] for c in state.charges]})
            self._json(404, {"error": "not_found"})

        def do_POST(self):
            url = urlsplit(self.path)
            body = self._body()
            if url.path == "/_control/reset":
                state.reset()
                return self._json(200, {"ok": True})
            if url.path == "/_control/release":
                state.release.set()
                return self._json(200, {"ok": True})
            if url.path == "/_control/config":
                if body is None or body.get("mode", state.mode) not in MODES:
                    return self._json(400, {"error": "bad_config", "modes": MODES})
                with state.lock:
                    state.mode = body.get("mode", state.mode)
                    state.delay = float(body.get("delay", state.delay))
                    state.fail_times = int(body.get("fail_times", state.fail_times))
                    state.retry_after = int(body.get("retry_after", state.retry_after))
                    if state.mode == "hang" and state.release.is_set():
                        state.release = threading.Event()
                return self._json(200, {"ok": True})
            if url.path != "/v1/charges":
                return self._json(404, {"error": "not_found"})
            if body is None or not isinstance(body.get("amount"), int) or body["amount"] <= 0 \
                    or not isinstance(body.get("reference"), str):
                return self._json(400, {"error": "bad_request"})
            mode = state.take_failure()
            self._note(mode)
            if mode == "hang":
                state.release.wait(HANG_LIMIT)
                return self._drop()
            if mode == "error_500":
                return self._json(500, {"error": "internal"})
            if mode == "rate_429":
                return self._json(429, {"error": "rate_limited"}, {"Retry-After": str(state.retry_after)})
            if mode == "slow":
                state.release.wait(state.delay)
            fp = json.dumps(body, sort_keys=True)
            status, result = state.record(body["amount"], body["reference"], self.headers.get("Idempotency-Key"), fp)
            if mode == "drop_after_charge":
                return self._drop()
            if mode == "drip":
                return self._drip(status, result, state.delay)
            self._json(status, result)

        def _drip(self, status: int, body: dict, gap: float):
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                for i in range(len(data)):
                    self.wfile.write(data[i:i + 1])
                    self.wfile.flush()
                    if state.release.wait(gap):
                        break
                self.wfile.write(data[i + 1:])
            except (ConnectionError, OSError):
                pass

    return Handler


def start(port: int = 0) -> tuple[ThreadingHTTPServer, State, str]:
    """다른 스레드에서 서버를 띄운다(시험용). (서버, 상태, 기본 주소)를 돌려준다. port=0 이면 빈 포트를 고른다."""
    state = State()
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(state))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, state, f"http://127.0.0.1:{server.server_address[1]}"


def stop(server: ThreadingHTTPServer, state: State) -> None:
    state.release.set()
    server.shutdown()
    server.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="가짜 결제 서비스")
    parser.add_argument("--port", type=int, default=8177)
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(State()))
    server.daemon_threads = True
    print(f"가짜 결제 서비스: http://127.0.0.1:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
