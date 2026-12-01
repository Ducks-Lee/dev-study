"""1단계 예제 데이터: 도서 대여 서비스의 책 목록.

1단계는 HTTP 자체를 보는 단계라서 DB 없이 메모리의 목록을 쓴다.
두 서버(raw_server.py, fastapi_app.py)가 같은 데이터를 돌려주도록 이 모듈을 함께 쓴다.
"""

BOOKS = [
    {"id": 1, "title": "데이터 중심 애플리케이션 설계", "author": "마틴 클레프만", "available": True},
    {"id": 2, "title": "HTTP 완벽 가이드", "author": "데이빗 고울리 외", "available": False},
    {"id": 3, "title": "클린 아키텍처", "author": "로버트 C. 마틴", "available": True},
]


def list_books() -> list[dict]:
    """책 목록을 돌려준다. 호출한 쪽이 고쳐도 원본이 바뀌지 않게 복사본을 준다."""
    return [dict(book) for book in BOOKS]
