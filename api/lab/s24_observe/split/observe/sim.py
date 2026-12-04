"""24단계 실험 4 전용: 정해 둔 오류 비율로 요청 지표만 만들어 내는 가짜 부하(실제 요청은 보내지 않는다).

경보 규칙이 "언제 울리는가"는 지표의 모양(초당 요청 수, 나쁜 비율, 바뀐 시각)만으로 정해진다. 그래서 대여 서비스에 실제로 오류를 일으키는 대신
같은 이름의 히스토그램(http_server_request_duration_seconds, service="slisim")을 0.1초마다 채운다. Prometheus 는 이것을 1초마다 긁고
30배 줄인 규칙(observe-config/rules-slo-fast.yml)으로 계산한다.

    python -m split.observe.sim            지표 9100, 조정 9101(POST /mode {"rate": 50, "bad": 0.2, "random": 0})

random=1 이면 요청마다 무작위로 bad 확률만큼 실패시킨다(한산한 시간의 우연한 실패. 씨앗을 고정해 다시 돌려도 같다).
random=0(기본)이면 나쁜 수를 고르게 흩어 정확히 bad 비율을 맞춘다.
"""

import json
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

from . import metrics

state = {"rate": 50.0, "bad": 0.0, "random": 0.0}
rng = random.Random(24)
lock = threading.Lock()


def loop(tick: float = 0.1) -> None:
    carry = bad_carry = 0.0
    while True:
        with lock:
            rate, bad, rand = state["rate"], state["bad"], state["random"]
        carry += rate * tick
        n, carry = int(carry), carry - int(carry)
        # 나쁜 수도 소수점을 다음 틱으로 넘긴다(0.1초에 5개 x 4% = 0.2개를 반올림하면 영영 0개. 교차검토 지적)
        if rand:
            n_bad = sum(1 for _ in range(n) if rng.random() < bad)
        else:
            bad_carry += n * bad
            n_bad = min(n, int(bad_carry))
            bad_carry -= n_bad
        for i in range(n):
            if i < n_bad:
                metrics.HTTP.labels("slisim", "/rentals", "POST", "500").observe(0.05)
            else:
                metrics.HTTP.labels("slisim", "/rentals", "POST", "201").observe(0.05)
        time.sleep(tick)


class Admin(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        with lock:
            for k in ("rate", "bad", "random"):
                if k in body:
                    state[k] = float(body[k])
            out = dict(state)
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def main() -> None:
    metrics.serve(9100)
    threading.Thread(target=loop, daemon=True).start()
    HTTPServer(("0.0.0.0", 9101), Admin).serve_forever()


if __name__ == "__main__":
    main()
