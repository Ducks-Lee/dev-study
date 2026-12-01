"""1단계 실험: 두 서버에 같은 HTTP 요청을 원문 그대로 보내고 응답을 비교한다.

- 두 서버를 각각 별도 프로세스로 띄우고, 실험이 끝나면 끈다.
- 요청은 socket 으로 직접 보낸다. curl 같은 도구가 몰래 채워 주는 헤더 없이,
  내가 쓴 글자 그대로 서버에 도착하게 하려는 것이다.
- 연결 하나에 요청 하나만 보낸다. 연결을 계속 쓰는(keep-alive) 경우는 이 실험의 범위 밖이다.

실행 (s01_http_basics 폴더에서): python experiment.py
결과를 파일로 남기려면: python experiment.py --out results.txt
  (셸의 '>' 로 저장하면 Windows PowerShell 5.1 에서는 UTF-16 으로 저장될 수 있어서,
   스크립트가 직접 UTF-8 로 쓰게 했다.)
"""

import argparse
import socket
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOST = "127.0.0.1"

SERVERS = {
    "A. 표준 라이브러리": (8001, [sys.executable, "raw_server.py", "8001"]),
    "B. uvicorn + FastAPI": (
        8002,
        [sys.executable, "-m", "uvicorn", "fastapi_app:app", "--port", "8002", "--http", "h11", "--log-level", "warning"],
    ),
}

# (실험 이름, 보낼 요청 원문). 줄 끝은 HTTP 규칙대로 \r\n 이다.
CASES = [
    ("1. 정상 조회", "GET /books HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"),
    ("2. 없는 주소", "GET /authors HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"),
    ("3. 구현하지 않은 메서드(POST)", "POST /books HTTP/1.1\r\nHost: localhost\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"),
    ("4. HEAD (본문 없이 헤더만 요청)", "HEAD /books HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"),
    ("5. XML을 달라고 요청(Accept)", "GET /books HTTP/1.1\r\nHost: localhost\r\nAccept: application/xml\r\nConnection: close\r\n\r\n"),
    ("6. 서버 코드에서 예외 발생", "GET /boom HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"),
    ("7. Host 헤더 없는 HTTP/1.1 요청", "GET /books HTTP/1.1\r\nConnection: close\r\n\r\n"),
    ("8. HTTP 형식이 아닌 글자", "HELLO\r\n\r\n"),
    ("9. 쿼리 문자열이 붙은 주소", "GET /books?view=all HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"),
]

BODY_PREVIEW = 160  # 본문은 앞부분만 보여 준다(바이트 기준이라 한글 중간에서 잘릴 수 있다).


def port_in_use(port: int) -> bool:
    try:
        with socket.create_connection((HOST, port), timeout=0.5):
            return True
    except OSError:
        return False


def wait_for_server(proc: subprocess.Popen, port: int, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"{port} 번 포트 서버가 시작하자마자 끝났다(종료 코드 {proc.returncode})")
        if port_in_use(port):
            return
        time.sleep(0.1)
    raise RuntimeError(f"{port} 번 포트의 서버가 {timeout}초 안에 뜨지 않았다")


def send_raw(port: int, request: str) -> tuple[bytes, str]:
    """요청 원문을 보내고 받은 바이트와, 수신이 끝난 이유를 돌려준다."""
    with socket.create_connection((HOST, port), timeout=3) as sock:
        sock.sendall(request.encode())
        chunks = []
        try:
            while chunk := sock.recv(65536):
                chunks.append(chunk)
            reason = "서버가 연결을 정상 종료"
        except TimeoutError:
            reason = "3초 동안 더 받은 것이 없어 중단(시간 초과)"
        except ConnectionResetError:
            reason = "서버가 연결을 강제로 끊음(연결 재설정)"
    return b"".join(chunks), reason


def describe(raw: bytes, reason: str) -> str:
    lines = [f"    (받은 바이트 {len(raw)}, 수신 종료: {reason})"]
    if not raw:
        lines.append("    (응답을 한 글자도 받지 못함)")
        return "\n".join(lines)
    if not raw.startswith(b"HTTP/"):
        lines.append("    (상태 줄이 없는 응답. 받은 원문을 그대로 보인다)")
        preview = raw[:BODY_PREVIEW].decode(errors="replace")
        more = " ..." if len(raw) > BODY_PREVIEW else ""
        lines.append(f"    원문: {preview!r}{more}")
        return "\n".join(lines)
    head, _, body = raw.partition(b"\r\n\r\n")
    lines += [f"    {line}" for line in head.decode(errors="replace").split("\r\n")]
    if body:
        preview = body[:BODY_PREVIEW].decode(errors="replace")
        more = f" ... (본문 전체 {len(body)}바이트)" if len(body) > BODY_PREVIEW else ""
        lines.append(f"    본문: {preview}{more}")
    else:
        lines.append("    본문: (없음)")
    return "\n".join(lines)


def stop(proc: subprocess.Popen) -> None:
    """자식 프로세스 하나를 끈다. 다른 프로세스 정리에 영향을 주지 않게 예외를 밖으로 내지 않는다."""
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
    except OSError:
        pass


def run(out) -> None:
    busy = [port for port, _ in SERVERS.values() if port_in_use(port)]
    if busy:
        raise RuntimeError(f"포트 {busy} 를 이미 다른 프로그램이 쓰고 있다. 직접 띄운 서버를 끄고 다시 실행한다")

    procs = []
    try:
        for port, cmd in SERVERS.values():
            proc = subprocess.Popen(cmd, cwd=HERE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            procs.append(proc)
            wait_for_server(proc, port)

        for title, request in CASES:
            print("=" * 70, file=out)
            print(f"[{title}]", file=out)
            print("보낸 요청:", file=out)
            for line in request.split("\r\n"):
                if line:
                    print(f"    {line}", file=out)
            for name, (port, _) in SERVERS.items():
                print(f"--- {name} 응답", file=out)
                print(describe(*send_raw(port, request)), file=out)
        print("=" * 70, file=out)
    finally:
        for proc in procs:
            stop(proc)


def main() -> int:
    parser = argparse.ArgumentParser(description="1단계 HTTP 응답 비교 실험")
    parser.add_argument("--out", help="결과를 UTF-8 로 저장할 파일 경로. 없으면 화면에 출력한다")
    args = parser.parse_args()
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            run(f)
        print(f"결과를 {args.out} 에 저장했다")
    else:
        run(sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
