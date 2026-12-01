"""방식 A: Python 표준 라이브러리(http.server)만으로 짠 책 목록 서버.

프레임워크가 대신 해 주던 일을 손으로 하면 무엇을 챙겨야 하는지 보려고 일부러 단순하게 짰다.
- GET 만 구현했다. 다른 메서드는 http.server 의 기본 동작에 맡긴다.
- /boom 은 서버 코드에서 예외가 났을 때의 동작을 보려는 실험용 주소다.

실행 (s01_http_basics 폴더에서): python raw_server.py 8001
"""

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from books import list_books


class BookHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/books":
            body = json.dumps(list_books()).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/boom":
            raise RuntimeError("실험용 예외")
        else:
            self.send_error(404)

    def log_message(self, format, *args):
        # 실험 출력이 섞이지 않게 접속 기록은 끈다.
        pass


def main() -> int:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8001
    server = ThreadingHTTPServer(("127.0.0.1", port), BookHandler)
    print(f"raw server: http://127.0.0.1:{port}/books", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
