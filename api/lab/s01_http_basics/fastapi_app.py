"""방식 B: FastAPI로 짠 책 목록 서버.

raw_server.py 와 같은 일을 한다. /boom 도 같은 실험용 주소다.

실행 (s01_http_basics 폴더에서): python -m uvicorn fastapi_app:app --port 8002
"""

from fastapi import FastAPI

from books import list_books

app = FastAPI(title="도서 대여 서비스 (1단계)")


@app.get("/books")
def get_books() -> list[dict]:
    return list_books()


@app.get("/boom")
def boom():
    raise RuntimeError("실험용 예외")
