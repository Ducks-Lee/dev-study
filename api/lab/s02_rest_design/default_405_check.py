"""FastAPI 기본 405 응답의 Allow 헤더를 확인하는 작은 재현 스크립트.

같은 주소에 GET, PUT, DELETE 를 등록하고 POST 를 보내면 Allow 에 무엇이 들어가는지 본다.
resource_app.py 는 이 기본 동작을 고쳐서 쓴다.

실행 (s02_rest_design 폴더에서): python default_405_check.py
"""

import warnings

from fastapi import FastAPI

warnings.filterwarnings("ignore", message="Using `httpx`")
from fastapi.testclient import TestClient  # noqa: E402

app = FastAPI()


@app.get("/items/{item_id}")
def get_item(item_id: int):
    return {"id": item_id}


@app.put("/items/{item_id}")
def put_item(item_id: int):
    return {"id": item_id}


@app.delete("/items/{item_id}")
def delete_item(item_id: int):
    return None


res = TestClient(app).post("/items/1")
print(f"등록한 메서드: GET, PUT, DELETE")
print(f"POST /items/1 -> {res.status_code}, Allow: {res.headers.get('allow')}")
