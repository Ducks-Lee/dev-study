"""3단계 실험: 잘못된 요청을 여러 종류 보내고, 두 오류 형식이 어떻게 답하는지 비교한다.

- 서버 세 개를 별도 프로세스로 띄운다(uvicorn, --http h11).
  A. 기본 형식(default_app), B. RFC 9457 형식(problem_app),
  A-debug. 기본 형식에 개발용 설정(debug=True)을 켠 것. 500 실험에서만 쓴다.
- 실험마다 먼저 /_debug/reset 으로 데이터를 처음 상태로 되돌린다. 그래서 실험 순서가 결과에 영향을 주지 않는다.
- 실험에 준비 단계(예: 먼저 대여하기)가 있으면 준비 요청을 보낸 뒤 마지막 요청의 응답만 기록한다.
- 오류 응답에 내부 정보(스택 트레이스, SQL, 예외 이름)가 들어 있는지 표시한다.
- 17–18번(Host 없는 요청, HTTP 형식이 아닌 글자)은 socket 으로 원문을 보낸다. httpx 는 이런 요청을 만들지 않는다.

실행 (s03_validation_errors 폴더에서): python experiment.py
결과를 파일로 남기려면: python experiment.py --out results.txt (실험이 끝까지 성공했을 때만 파일을 쓴다)
"""

import argparse
import io
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
HOST = "127.0.0.1"

SERVERS = {
    "A. 기본 형식": (8021, "default_app:app", {}),
    "B. RFC 9457": (8022, "problem_app:app", {}),
    "A-debug": (8023, "default_app:app", {"BOOKS_DEBUG": "1"}),
}
MAIN = ["A. 기본 형식", "B. RFC 9457"]
WITH_DEBUG = MAIN + ["A-debug"]

LEAK_MARKERS = ("Traceback", "sqlite", "IntegrityError", "CHECK constraint", "INSERT INTO", "RuntimeError", 'File "', "실험용 예외")

BOOK = {"title": "리팩터링", "author": "마틴 파울러", "isbn": "9791162242742", "copies": 1}
JSON_HEADERS = {"content-type": "application/json"}
RENT_BOOK_2 = ("POST", "/rentals", {"json": {"book_id": 2, "member": "kim"}})

# (번호와 이름, 준비 요청 목록, 측정할 요청, 보낼 서버)
CASES = [
    ("1. JSON 문법 오류", [], ("POST", "/books", {"content": b'{"title": "x",', "headers": JSON_HEADERS}), MAIN),
    ("2. 본문 형식이 JSON이 아님(text/plain)", [], ("POST", "/books", {"content": b'{"title": "x"}', "headers": {"content-type": "text/plain"}}), MAIN),
    ("3. 타입 오류(copies에 글자)", [], ("POST", "/books", {"json": {**BOOK, "copies": "두 권"}}), MAIN),
    ("4. 숫자 모양 글자(copies에 \"2\")", [], ("POST", "/books", {"json": {**BOOK, "copies": "2"}}), MAIN),
    ("5. 필수 필드 누락(author 없음)", [], ("POST", "/books", {"json": {k: v for k, v in BOOK.items() if k != "author"}}), MAIN),
    ("6. 범위 밖 값(copies -1, 빈 제목)", [], ("POST", "/books", {"json": {**BOOK, "copies": -1, "title": ""}}), MAIN),
    ("7. 모르는 필드(copise)", [], ("POST", "/books", {"json": {**BOOK, "copise": 3}}), MAIN),
    ("8. 업무 규칙 위반(대여 중인데 권수를 0으로)", [RENT_BOOK_2], ("PATCH", "/books/2", {"json": {"copies": 0}}), MAIN),
    ("9. 업무 규칙 위반(대여 중인 책 삭제)", [RENT_BOOK_2], ("DELETE", "/books/2", {}), MAIN),
    ("10. 업무 규칙 위반(남은 권수 없음)", [RENT_BOOK_2], ("POST", "/rentals", {"json": {"book_id": 2, "member": "lee"}}), MAIN),
    ("11. 중복(이미 있는 ISBN)", [], ("POST", "/books", {"json": {**BOOK, "isbn": "9791158391140"}}), MAIN),
    ("12. 없는 자원(책 999번)", [], ("GET", "/books/999", {}), MAIN),
    ("13. 주소의 번호가 숫자가 아님(/books/abc)", [], ("GET", "/books/abc", {}), MAIN),
    ("14. 허용하지 않는 메서드(POST /books/1)", [], ("POST", "/books/1", {}), MAIN),
    ("15. DB 제약조건만 막는 규칙(회원 이름 60자)", [], ("POST", "/rentals", {"json": {"book_id": 1, "member": "x" * 60}}), WITH_DEBUG),
    ("16. 서버 코드에서 예외(/boom)", [], ("GET", "/boom", {}), WITH_DEBUG),
]

RAW_CASES = [
    ("17. Host 헤더 없는 HTTP/1.1 요청(uvicorn이 앱보다 먼저 답함)", "GET /books HTTP/1.1\r\nConnection: close\r\n\r\n"),
    ("18. HTTP 형식이 아닌 글자(uvicorn이 앱보다 먼저 답함)", "HELLO\r\n\r\n"),
]

PREVIEW = 260


def port_in_use(port: int) -> bool:
    try:
        with socket.create_connection((HOST, port), timeout=0.5):
            return True
    except OSError:
        return False


EXPECTED_TITLE = {
    "default_app:app": "도서 대여 서비스 (3단계, 기본 오류 형식)",
    "problem_app:app": "도서 대여 서비스 (3단계, RFC 9457 오류 형식)",
}


def start(module_app: str, port: int, extra_env: dict) -> subprocess.Popen:
    cmd = [sys.executable, "-m", "uvicorn", module_app, "--host", HOST, "--port", str(port),
           "--workers", "1", "--http", "h11", "--log-level", "critical"]
    # 바깥 셸에 BOOKS_DB(파일 DB)나 BOOKS_DEBUG 가 설정돼 있어도 실험 조건이 바뀌지 않게 지우고 시작한다.
    # 특히 BOOKS_DB 가 같은 파일을 가리키면, 서버가 시작할 때 표를 지우고 다시 만들어서 그 파일의 데이터가 사라진다.
    env = {k: v for k, v in os.environ.items() if k not in ("BOOKS_DB", "BOOKS_DEBUG")}
    env.update(extra_env)
    return subprocess.Popen(cmd, cwd=HERE, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def wait_ready(proc: subprocess.Popen, port: int) -> None:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"{port} 번 포트 서버가 시작하자마자 끝났다(종료 코드 {proc.returncode})")
        if port_in_use(port):
            return
        time.sleep(0.1)
    raise RuntimeError(f"{port} 번 포트 서버가 10초 안에 뜨지 않았다")


def check_identity(client: httpx.Client, port: int, module_app: str) -> None:
    """포트에 연결된 서버가 내가 띄운 앱이 맞는지 OpenAPI 문서의 제목으로 확인한다."""
    title = client.get(f"http://{HOST}:{port}/openapi.json").json()["info"]["title"]
    if title != EXPECTED_TITLE[module_app]:
        raise RuntimeError(f"{port} 번 포트의 서버가 예상한 앱이 아니다(제목: {title})")


def stop(proc: subprocess.Popen) -> None:
    """자식 프로세스 하나를 끈다. 실패해도 예외를 밖으로 내지 않아서 다른 자식의 정리가 이어진다."""
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
            proc.wait(timeout=5)
        except Exception as exc:  # noqa: BLE001 - 정리 실패는 알리고 넘어간다
            print(f"경고: 프로세스 {proc.pid} 를 끄지 못했다: {exc}", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001
        print(f"경고: 프로세스 {proc.pid} 정리 중 오류: {exc}", file=sys.stderr)


def leaks(text: str) -> list[str]:
    return [m for m in LEAK_MARKERS if m in text]


HOME = str(Path.home())


def describe(status: int | str, content_type: str, body: str) -> list[str]:
    found = leaks(body)
    body = body.replace(HOME, "~")  # 스택 트레이스에 찍힌 내 컴퓨터의 사용자 폴더 경로를 결과 파일에 남기지 않는다
    lines = [f"    상태 코드: {status} | Content-Type: {content_type or '(없음)'}"]
    preview = body if len(body) <= PREVIEW else body[:PREVIEW] + f" ... (본문 전체 {len(body)}글자)"
    lines.append(f"    본문: {preview if body else '(없음)'}")
    lines.append(f"    내부 정보 노출: {'있음 - ' + ', '.join(found) if found else '없음'}")
    return lines


def send(client: httpx.Client, port: int, method: str, path: str, kwargs: dict) -> httpx.Response:
    return client.request(method, f"http://{HOST}:{port}{path}", **kwargs)


def send_raw(port: int, request: str) -> bytes:
    with socket.create_connection((HOST, port), timeout=3) as sock:
        sock.sendall(request.encode())
        chunks = []
        while chunk := sock.recv(65536):
            chunks.append(chunk)
    return b"".join(chunks)


def run(out) -> None:
    busy = [port for port, _, _ in SERVERS.values() if port_in_use(port)]
    if busy:
        raise RuntimeError(f"포트 {busy} 를 이미 다른 프로그램이 쓰고 있다. 직접 띄운 서버를 끄고 다시 실행한다")

    procs = []
    try:
        for port, module_app, env in SERVERS.values():
            proc = start(module_app, port, env)
            procs.append(proc)
            wait_ready(proc, port)

        with httpx.Client(timeout=5) as client:
            for port, module_app, _ in SERVERS.values():
                check_identity(client, port, module_app)
            for title, setup, (method, path, kwargs), targets in CASES:
                print("=" * 78, file=out)
                print(f"[{title}]", file=out)
                for s_method, s_path, s_kwargs in setup:
                    print(f"준비 요청: {s_method} {s_path} {s_kwargs.get('json', '')}", file=out)
                shown = kwargs.get("json", kwargs.get("content", ""))
                if isinstance(shown, bytes):
                    shown = shown.decode()
                print(f"측정 요청: {method} {path} {shown}", file=out)
                for name in targets:
                    port = SERVERS[name][0]
                    reset = send(client, port, "POST", "/_debug/reset", {})
                    if reset.status_code != 204:
                        raise RuntimeError(f"{name} 초기화 실패: {reset.status_code}")
                    for s_method, s_path, s_kwargs in setup:
                        prep = send(client, port, s_method, s_path, s_kwargs)
                        if prep.status_code >= 400:
                            raise RuntimeError(f"{name} 준비 요청 실패: {prep.status_code} {prep.text}")
                    res = send(client, port, method, path, kwargs)
                    print(f"--- {name}", file=out)
                    for line in describe(res.status_code, res.headers.get("content-type", ""), res.text):
                        print(line, file=out)
                    if "allow" in res.headers:
                        print(f"    Allow: {res.headers['allow']}", file=out)

        for title, request in RAW_CASES:
            print("=" * 78, file=out)
            print(f"[{title}]", file=out)
            print(f"측정 요청(원문): {request!r}", file=out)
            for name in MAIN:
                raw = send_raw(SERVERS[name][0], request)
                head, _, body = raw.partition(b"\r\n\r\n")
                lines = head.decode(errors="replace").split("\r\n")
                status = lines[0]
                content_type = next((l.split(":", 1)[1].strip() for l in lines[1:] if l.lower().startswith("content-type:")), "")
                print(f"--- {name}", file=out)
                for line in describe(status, content_type, body.decode(errors="replace")):
                    print(line, file=out)
        print("=" * 78, file=out)
    finally:
        for proc in procs:
            stop(proc)


def main() -> int:
    parser = argparse.ArgumentParser(description="3단계 오류 응답 비교 실험")
    parser.add_argument("--out", help="결과를 UTF-8 로 저장할 파일 경로. 없으면 화면에 출력한다")
    args = parser.parse_args()
    if args.out:
        buffer = io.StringIO()
        run(buffer)  # 실험이 중간에 실패하면 예외가 나서 기존 파일을 덮어쓰지 않는다
        Path(args.out).write_text(buffer.getvalue(), encoding="utf-8", newline="\n")
        print(f"결과를 {args.out} 에 저장했다")
    else:
        run(sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
