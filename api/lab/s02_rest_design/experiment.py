"""2단계 실험: 같은 요청을 두 번 보냈을 때 서버에 남는 효과와, 두 주소 설계 방식을 비교한다.

- 두 서버를 각각 별도 프로세스로 띄우고 실제 HTTP 로 요청한다(httpx). 실험이 끝나면 끈다.
- 서버에 남은 책과 대여 기록은 실험용 주소 /_debug/state 로 본다.
- 3번 비교는 두 서버를 /_debug/reset 으로 처음 데이터로 되돌린 뒤 한다.
- 서버를 새로 띄운 직후의 데이터(store.py 의 처음 3권)에서 시작해 아래 순서대로 진행한다.
  앞 실험이 바꾼 데이터를 뒤 실험이 이어 쓰므로, 실험 순서를 바꾸면 결과도 바뀐다.

실행 (s02_rest_design 폴더에서): python experiment.py
결과를 파일로 남기려면: python experiment.py --out results.txt
"""

import argparse
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
HOST = "127.0.0.1"
A_PORT, B_PORT = 8011, 8012

SERVERS = {
    "A. 동작 이름 주소": (A_PORT, "action_style_app:app"),
    "B. 자원 중심 주소": (B_PORT, "resource_app:app"),
}

# RFC 9110 9.2.2절: 멱등이라고 정의된 메서드
IDEMPOTENT_METHODS = {"GET", "HEAD", "OPTIONS", "TRACE", "PUT", "DELETE"}


def port_in_use(port: int) -> bool:
    try:
        with socket.create_connection((HOST, port), timeout=0.5):
            return True
    except OSError:
        return False


def start(module_app: str, port: int) -> subprocess.Popen:
    cmd = [sys.executable, "-m", "uvicorn", module_app, "--port", str(port), "--http", "h11", "--log-level", "warning"]
    return subprocess.Popen(cmd, cwd=HERE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def wait_ready(proc: subprocess.Popen, port: int) -> None:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"{port} 번 포트 서버가 시작하자마자 끝났다(종료 코드 {proc.returncode})")
        if port_in_use(port):
            return
        time.sleep(0.1)
    raise RuntimeError(f"{port} 번 포트 서버가 10초 안에 뜨지 않았다")


def stop(proc: subprocess.Popen) -> None:
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
    except OSError:
        pass


def short(res: httpx.Response) -> str:
    parts = [f"{res.status_code}"]
    if "location" in res.headers:
        parts.append(f"Location: {res.headers['location']}")
    if "allow" in res.headers:
        parts.append(f"Allow: {res.headers['allow']}")
    body = res.text if res.content else "(본문 없음)"
    parts.append(body if len(body) <= 120 else body[:120] + " ...")
    return " | ".join(parts)


def get_state(client: httpx.Client) -> dict:
    """책과 대여 기록을 받는다. 조회가 실패하면 비교가 무의미하므로 바로 멈춘다."""
    res = client.get("/_debug/state")
    res.raise_for_status()
    state = res.json()
    if set(state) != {"books", "rentals"}:
        raise RuntimeError(f"상태 조회 응답이 예상과 다르다: {state}")
    return state


def idempotency_section(client: httpx.Client, out) -> None:
    print("\n## 1. 같은 요청을 두 번 보내기 (B. 자원 중심 주소)\n", file=out)
    cases = [
        ("GET /books", "GET", "/books", None),
        ("POST /books", "POST", "/books", {"title": "리팩터링", "author": "마틴 파울러", "copies": 1}),
        ("PUT /books/1 (전체 교체)", "PUT", "/books/1", {"title": "데이터 중심 애플리케이션 설계 (개정판)", "author": "마틴 클레프만", "copies": 2}),
        ("PATCH /books/2 (권수만 3으로)", "PATCH", "/books/2", {"copies": 3}),
        ("DELETE /books/3", "DELETE", "/books/3", None),
        ("POST /rentals (1번 책 대여)", "POST", "/rentals", {"book_id": 1, "member": "kim"}),
        ("PATCH /rentals/1 (반납 표시)", "PATCH", "/rentals/1", {"returned": True}),
    ]
    rows = []
    for title, method, url, body in cases:
        before = get_state(client)
        r1 = client.request(method, url, json=body)
        after1 = get_state(client)
        r2 = client.request(method, url, json=body)
        after2 = get_state(client)
        changed = "예" if before != after1 else "아니오"
        same = "같음" if after1 == after2 else "다름"
        print(f"[{title}]", file=out)
        print(f"    1회째 응답: {short(r1)}", file=out)
        print(f"    2회째 응답: {short(r2)}", file=out)
        print(f"    1회째에 상태가 바뀌었나: {changed} / 1회 뒤와 2회 뒤의 상태: {same}", file=out)
        rows.append((title, r1.status_code, r2.status_code, changed, same))
    print("\n요약 (요청 | 1회째 | 2회째 | 1회째에 상태 변화 | 1회 뒤와 2회 뒤 상태)", file=out)
    for row in rows:
        print("    " + " | ".join(str(x) for x in row), file=out)


def put_vs_patch_section(client: httpx.Client, out) -> None:
    print("\n## 2. PUT(전체 교체)과 PATCH(일부 수정)에 같은 일부 필드만 보내기 (B)\n", file=out)
    before = client.get("/books/2").json()
    r_put = client.put("/books/2", json={"title": "HTTP 완벽 가이드 (2판)"})
    after_put = client.get("/books/2").json()
    r_patch = client.patch("/books/2", json={"title": "HTTP 완벽 가이드 (2판)"})
    after_patch = client.get("/books/2").json()
    print(f"    시작 상태:             {json.dumps(before, ensure_ascii=False)}", file=out)
    print(f"    PUT  {{title만}} 응답:  {short(r_put)}", file=out)
    print(f"    PUT 뒤 다시 조회:      {json.dumps(after_put, ensure_ascii=False)}", file=out)
    print(f"    PATCH {{title만}} 응답: {short(r_patch)}", file=out)
    print(f"    PATCH 뒤 다시 조회:    {json.dumps(after_patch, ensure_ascii=False)}", file=out)


def compare_section(a: httpx.Client, b: httpx.Client, out) -> None:
    print("\n## 3. 같은 일을 두 방식으로 하기 (두 서버 모두 처음 데이터로 되돌린 뒤)\n", file=out)
    for client in (a, b):
        client.post("/_debug/reset").raise_for_status()
    tasks = [
        ("책 한 권 조회", ("POST", "/getBook", {"id": 1}), ("GET", "/books/1", None)),
        ("책 등록", ("POST", "/createBook", {"title": "테스트 주도 개발", "author": "켄트 벡", "copies": 1}),
         ("POST", "/books", {"title": "테스트 주도 개발", "author": "켄트 벡", "copies": 1})),
        ("대여하기", ("POST", "/rentBook", {"book_id": 1, "member": "lee"}), ("POST", "/rentals", {"book_id": 1, "member": "lee"})),
        ("없는 책 삭제", ("POST", "/deleteBook", {"id": 999}), ("DELETE", "/books/999", None)),
    ]
    for title, (am, au, ab), (bm, bu, bb) in tasks:
        print(f"[{title}]", file=out)
        print(f"    A: {am} {au} -> {short(a.request(am, au, json=ab))}", file=out)
        print(f"    B: {bm} {bu} -> {short(b.request(bm, bu, json=bb))}", file=out)

    print("\n## 4. 주소와 메서드 수 (OpenAPI 문서에서 셈. 실험용 /_debug 주소는 뺌)\n", file=out)
    for name, client in (("A. 동작 이름 주소", a), ("B. 자원 중심 주소", b)):
        paths = {p: ops for p, ops in client.get("/openapi.json").json()["paths"].items() if not p.startswith("/_debug")}
        ops = [(m.upper(), p) for p, methods in paths.items() for m in methods]
        idem = [op for op in ops if op[0] in IDEMPOTENT_METHODS]
        print(f"[{name}]", file=out)
        print(f"    주소 {len(paths)}개, 주소와 메서드 조합 {len(ops)}개", file=out)
        print(f"    메서드만 보고 '두 번 보내도 효과가 같다'고 알 수 있는 조합: {len(idem)}개 / {len(ops)}개", file=out)
        print(f"    조합 목록: {', '.join(f'{m} {p}' for m, p in ops)}", file=out)

    print("\n## 5. 405 응답의 Allow 헤더 (B, 기본 동작을 고친 뒤)\n", file=out)
    for method, url in (("POST", "/books/1"), ("DELETE", "/rentals/1")):
        print(f"    {method} {url} -> {short(b.request(method, url))}", file=out)


def run(out) -> None:
    busy = [port for port, _ in SERVERS.values() if port_in_use(port)]
    if busy:
        raise RuntimeError(f"포트 {busy} 를 이미 다른 프로그램이 쓰고 있다. 직접 띄운 서버를 끄고 다시 실행한다")
    procs = []
    try:
        for port, module_app in SERVERS.values():
            proc = start(module_app, port)
            procs.append(proc)  # 준비를 기다리다 실패해도 정리되도록 먼저 목록에 넣는다
            wait_ready(proc, port)
        with httpx.Client(base_url=f"http://{HOST}:{A_PORT}") as a, httpx.Client(base_url=f"http://{HOST}:{B_PORT}") as b:
            print("# 2단계 실험 결과", file=out)
            idempotency_section(b, out)
            put_vs_patch_section(b, out)
            compare_section(a, b, out)
    finally:
        for proc in procs:
            stop(proc)


def main() -> int:
    parser = argparse.ArgumentParser(description="2단계 주소 설계와 멱등성 실험")
    parser.add_argument("--out", help="결과를 UTF-8 로 저장할 파일 경로. 없으면 화면에 출력한다")
    args = parser.parse_args()
    if args.out:
        # 실험이 끝까지 성공했을 때만 기존 결과 파일을 바꾼다.
        tmp = args.out + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                run(f)
            os.replace(tmp, args.out)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        print(f"saved: {args.out}")
    else:
        run(sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
