"""구조 B의 인프라 계층: 저장소 약속(ports.Repository)을 PostgreSQL로 구현한다.

5단계 PgRepository 를 이어 쓴다. SQL은 이 파일에만 있다. 드라이버는 psycopg 3, 연결은 연결 묶음에서 빌린다.
트랜잭션 하나 = 연결 하나다. transaction() 이 연결을 하나 빌려 BEGIN 하고, 그 안의 메서드 호출은 모두 같은 연결을 쓴다.

6단계에서 바뀐 것
- 회원 행에 email, role, suspended 를 읽는다. 비밀번호 해시는 find_credentials 만 읽는다(다른 조회에 섞이지 않게)
- 세션, 새로 고침 토큰, JWT 차단 목록을 다루는 메서드를 더했다
- 5단계의 동시성 비교용 설정(serializable 과 재시도, 일부러 늦추기, 조회 화면용 트랜잭션)은 뺐다.
  잠금 방식은 5단계 기본값인 for_update 와 비교용 none 만 남겼다

9단계에서 바뀐 것
- 책 행의 version, updated_at 을 읽는다(마이그레이션 0006). 표현 계층이 ETag 와 Last-Modified 를 만든다
- save_book 이 version 을 1 올리고 updated_at 을 고친 시각(clock_timestamp)으로 바꾼다. expected_version 을 주면
  "그 판일 때만" 고친다(UPDATE … WHERE version = %s). 다른 요청이 먼저 고쳤으면 None 을 돌려준다(412 로 바뀐다)
- list_fingerprint: 목록 요약 ETag(실험용)에 쓰는 (개수, 가장 늦은 수정 시각, 가장 큰 번호)
- reset 이 요청 수 카운터(rate_counters)도 비운다

8단계에서 바뀐 것
- 회원 행의 api_version(계정에 고정된 API 버전, 마이그레이션 0005)을 읽고 쓰는 pin_api_version 을 더했다

7단계에서 바뀐 것
- 책 행에 created_at(등록 시각)을 읽는다(마이그레이션 0004)
- 목록 조회를 두 방식으로 나눴다. list_books_page(OFFSET), list_books_after(커서 위치 다음부터, 키셋 방식)
- 제목 정렬은 COLLATE "C"(글자의 바이트 순서)로 한다. DB 기본 정렬 규칙(en_US.utf8 등)은 운영체제 라이브러리에 따라
  순서가 달라질 수 있고, 메모리 저장소(파이썬 문자열 비교)와 순서를 맞추기도 어렵다. 인덱스도 같은 규칙으로 만든다(0004)
"""

import os
import threading
from contextlib import contextmanager
from datetime import datetime

import psycopg
from psycopg import errors
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .domain import (Book, BookFilter, BookHasActiveRentals, Keyset, Sort, CopiesBelowRented, DuplicateIsbn, Member, NoCopiesLeft,
                     Rental, RentalLimitExceeded, MAX_ACTIVE_RENTALS)

MEMBER_COLUMNS = ("id", "name", "grade", "email", "role", "suspended")
MEMBER_SELECT = ", ".join(MEMBER_COLUMNS)
MEMBER_SELECT_M = ", ".join("m." + c for c in MEMBER_COLUMNS)

BOOK_SELECT = "id, title, author, isbn, copies, created_at, version, updated_at"
# 정렬 기준 → SQL 식. 허용 목록(domain.SORT_FIELDS) 밖의 값은 여기까지 오지 못한다. 사용자 값을 SQL 글자로 이어 붙이지 않는다
SORT_SQL = {"id": "id", "title": 'title COLLATE "C"', "created_at": "created_at"}

DEFAULT_URL = "postgresql://api:api@127.0.0.1:5470/library_s09"
LOCK_MODES = ("none", "for_update")

# 예제 데이터. 4단계 SqliteRepository 와 같다. 데이터는 옮기지 않고 reset() 이 새로 넣는다.
INITIAL_BOOKS = [
    ("데이터 중심 애플리케이션 설계", "마틴 클레프만", "9791158391140", 2),
    ("HTTP 완벽 가이드", "데이빗 고울리 외", "9788966261208", 1),
    ("클린 아키텍처", "로버트 C. 마틴", "9788966262472", 1),
    ("오브젝트", "조영호", "9791158391409", 3),
]
# 이름, 등급, 이메일, 역할. example.com 은 예시용 도메인이다. 비밀번호는 여기 두지 않는다(reset 의 password_hashes)
INITIAL_MEMBERS = [("김민준", "regular", "minjun@example.com", "member"),
                   ("이서연", "premium", "seoyeon@example.com", "member"),
                   ("관리자", "regular", "admin@example.com", "admin")]

# DB 제약조건 이름. 0001 은 PostgreSQL 이 붙인 기본 이름, 0002 는 마이그레이션 파일에 적은 이름이다.
ISBN_UNIQUE = "books_isbn_key"
RENTAL_BOOK_FK = "rentals_book_id_fkey"

# 마이그레이션 0002 의 검사 제약조건 이름 → 도메인 오류
CHECK_ERRORS = {
    "books_rented_within_copies": lambda: NoCopiesLeft("빌릴 수 있는 권수가 남지 않았습니다(DB 제약조건)", available=0),
    "members_active_within_limit": lambda: RentalLimitExceeded(
        f"대여 한도를 넘었습니다(DB 제약조건, 최대 {MAX_ACTIVE_RENTALS}권)", limit=MAX_ACTIVE_RENTALS),
}


def database_url() -> str:
    """서버용 DB 주소. 빈 문자열이나 postgresql:// 가 아닌 값이면 RuntimeError.
    빈 문자열을 그대로 넘기면 libpq 가 기본값(이 컴퓨터의 5432번 포트, OS 계정 이름의 DB)으로 접속하기 때문이다."""
    url = os.environ.get("BOOKS_DATABASE_URL", DEFAULT_URL)
    if not url.startswith(("postgresql://", "postgres://")):
        raise RuntimeError("BOOKS_DATABASE_URL 은 postgresql:// 로 시작해야 한다(쓰지 않으려면 변수를 지운다)")
    return url


class PgRepository:
    def __init__(self, url: str | None = None, lock_mode: str = "for_update",
                 pool_size: int = 10, pool_timeout: float = 30.0):
        if lock_mode not in LOCK_MODES:
            raise ValueError(f"lock_mode 는 {LOCK_MODES} 중 하나여야 한다: {lock_mode}")
        self.lock_mode = lock_mode
        # autocommit=True 로 빌리고 BEGIN/COMMIT 은 conn.transaction() 이 직접 보낸다.
        # 연결은 1개로 시작해 max_size 까지 늘어난다. 모두 빌려 갔으면 pool_timeout 초 기다린 뒤 PoolTimeout 이 난다.
        self.pool = ConnectionPool(url or database_url(), min_size=1, max_size=pool_size, open=True,
                                   timeout=pool_timeout, kwargs={"autocommit": True, "row_factory": dict_row})
        self.local = threading.local()
        self._count_lock = threading.Lock()
        self.query_count = 0  # 이 저장소가 DB에 보낸 SQL 문장 수. BEGIN, COMMIT 은 세지 않는다

    def close(self) -> None:
        self.pool.close()

    # --- 트랜잭션 ---
    @contextmanager
    def transaction(self):
        """트랜잭션. 격리 수준은 DB 기본값(READ COMMITTED)이다.
        이미 열린 트랜잭션 안이면 새로 열지 않고 같은 연결을 쓴다."""
        if getattr(self.local, "conn", None) is not None:
            yield
            return
        with self.pool.connection() as conn:
            self.local.conn = conn
            try:
                with conn.transaction():  # BEGIN … 예외 없이 끝나면 COMMIT, 예외면 ROLLBACK
                    yield
            finally:
                self.local.conn = None

    def _q(self, sql: str, params: tuple = ()):
        """이 저장소의 모든 SQL이 지나는 곳. 문장 수를 여기서 센다."""
        with self._count_lock:
            self.query_count += 1
        return self.local.conn.execute(sql, params)

    def _lock_clause(self) -> str:
        return " FOR UPDATE" if self.lock_mode == "for_update" else ""

    def reset(self, password_hashes: dict[str, str] | None = None) -> None:
        """표를 비우고 예제 데이터를 다시 넣는다. 표 구조(마이그레이션)는 건드리지 않는다."""
        hashes = password_hashes or {}
        with self.transaction():
            self._q("TRUNCATE rate_counters, token_denylist, sessions, rentals, members, books RESTART IDENTITY CASCADE")
            for book in INITIAL_BOOKS:
                self._q("INSERT INTO books (title, author, isbn, copies) VALUES (%s, %s, %s, %s)", book)
            for name, grade, email, role in INITIAL_MEMBERS:
                self._q("INSERT INTO members (name, grade, email, role, password_hash) VALUES (%s, %s, %s, %s, %s)",
                        (name, grade, email, role, hashes.get(email)))

    # --- 책 ---
    @staticmethod
    def _where(filt: BookFilter) -> tuple[list[str], list]:
        conds, params = [], []
        if filt.author is not None:
            conds.append("author = %s")
            params.append(filt.author)
        if filt.available is True:
            conds.append("copies > rented")   # rented 는 0002 의 트리거가 고치는 "대여 중인 권수"
        elif filt.available is False:
            conds.append("copies <= rented")
        return conds, params

    @staticmethod
    def _order(sort: Sort) -> str:
        direction = "DESC" if sort.descending else "ASC"
        if sort.field == "id":
            return f"id {direction}"
        # 두 번째 기준(id)도 같은 방향으로 둔다. 그래야 (값, id) 인덱스 하나를 앞이나 뒤로 읽으며 쓸 수 있다
        return f"{SORT_SQL[sort.field]} {direction}, id {direction}"

    def list_books_page(self, filt: BookFilter, sort: Sort, offset: int, limit: int) -> list[Book]:
        conds, params = self._where(filt)
        where = f" WHERE {' AND '.join(conds)}" if conds else ""
        rows = self._q(f"SELECT {BOOK_SELECT} FROM books{where} ORDER BY {self._order(sort)} LIMIT %s OFFSET %s",
                       (*params, limit, offset))
        return [_book(r) for r in rows]

    def list_books_after(self, filt: BookFilter, sort: Sort, after: Keyset | None, limit: int) -> list[Book]:
        conds, params = self._where(filt)
        if after is not None:
            op = "<" if sort.descending else ">"
            if sort.field == "id":
                conds.append(f"id {op} %s")
                params.append(after.id)
            else:
                # 행 비교: (a, b) > (x, y) 는 a > x 이거나, a = x 이면서 b > y 라는 뜻이다(사전 순서)
                conds.append(f"({SORT_SQL[sort.field]}, id) {op} (%s, %s)")
                params += [after.value, after.id]
        where = f" WHERE {' AND '.join(conds)}" if conds else ""
        rows = self._q(f"SELECT {BOOK_SELECT} FROM books{where} ORDER BY {self._order(sort)} LIMIT %s",
                       (*params, limit))
        return [_book(r) for r in rows]

    def count_books(self, filt: BookFilter) -> int:
        conds, params = self._where(filt)
        where = f" WHERE {' AND '.join(conds)}" if conds else ""
        return self._q(f"SELECT count(*) AS n FROM books{where}", tuple(params)).fetchone()["n"]

    def list_fingerprint(self, filt: BookFilter) -> tuple[int, datetime | None, int | None]:
        """9단계 실험용: 조건에 맞는 책의 (개수, 가장 늦은 수정 시각, 가장 큰 번호). 목록 전체를 읽지 않고 한 줄로 요약한다."""
        conds, params = self._where(filt)
        where = f" WHERE {' AND '.join(conds)}" if conds else ""
        row = self._q(f"SELECT count(*) AS n, max(updated_at) AS m, max(id) AS i FROM books{where}", tuple(params)).fetchone()
        return row["n"], row["m"], row["i"]

    def get_book(self, book_id: int) -> Book | None:
        row = self._q(f"SELECT {BOOK_SELECT} FROM books WHERE id = %s" + self._lock_clause(),
                      (book_id,)).fetchone()
        return None if row is None else _book(row)

    def find_book_by_isbn(self, isbn: str) -> Book | None:
        row = self._q(f"SELECT {BOOK_SELECT} FROM books WHERE isbn = %s", (isbn,)).fetchone()
        return None if row is None else _book(row)

    def add_book(self, title: str, author: str, isbn: str, copies: int) -> Book:
        try:
            row = self._q("INSERT INTO books (title, author, isbn, copies) VALUES (%s, %s, %s, %s) "
                          "RETURNING id, created_at, version, updated_at", (title, author, isbn, copies)).fetchone()
        except errors.UniqueViolation as e:
            # 같은 ISBN 등록이 동시에 들어오면 둘 다 "아직 없다"고 읽고 저장할 수 있다. 이때 UNIQUE 가 막는다
            raise _duplicate_isbn(e, isbn) from e
        return Book(row["id"], title, author, isbn, copies, row["created_at"], row["version"], row["updated_at"])

    def save_book(self, book: Book, expected_version: int | None = None) -> Book | None:
        """책 내용을 저장하고 version 을 1 올린다. 저장한 책(새 version, updated_at)을 돌려준다.
        expected_version 을 주면 그 판일 때만 저장하고, 아니면(다른 요청이 먼저 고침) 아무것도 바꾸지 않고 None.
        updated_at 은 now()(트랜잭션 시작 시각)가 아니라 clock_timestamp()(이 문장을 실행한 시각)다.
        먼저 시작했지만 행 잠금을 늦게 얻은 트랜잭션이 더 이른 시각을 적어, 수정 시각이 거꾸로 가는 일을 막는다."""
        sql = ("UPDATE books SET title = %s, author = %s, isbn = %s, copies = %s, version = version + 1, "
               "updated_at = clock_timestamp() WHERE id = %s")
        params: tuple = (book.title, book.author, book.isbn, book.copies, book.id)
        if expected_version is not None:
            sql += " AND version = %s"
            params += (expected_version,)
        try:
            row = self._q(sql + f" RETURNING {BOOK_SELECT}", params).fetchone()
        except errors.UniqueViolation as e:
            raise _duplicate_isbn(e, book.isbn) from e
        except errors.CheckViolation as e:
            if e.diag.constraint_name == "books_rented_within_copies":
                raise CopiesBelowRented(f"책 {book.id}번은 대여 중인 권수보다 적게 줄일 수 없습니다(DB 제약조건)",
                                        requested=book.copies) from e
            raise
        return None if row is None else _book(row)

    def delete_book(self, book_id: int, expected_version: int | None = None) -> bool:
        """expected_version 을 주면 DELETE … AND version = %s 로 조건과 지우기를 한 문장에 한다(조건부 저장과 같은 이유).
        False 면 호출한 쪽이 트랜잭션을 되돌린다(앞에서 지운 반납 기록도 함께 되돌아간다)."""
        self._q("DELETE FROM rentals WHERE book_id = %s AND returned", (book_id,))
        sql, params = "DELETE FROM books WHERE id = %s", (book_id,)
        if expected_version is not None:
            sql, params = sql + " AND version = %s", (book_id, expected_version)
        try:
            return self._q(sql + " RETURNING id", params).fetchone() is not None
        except errors.ForeignKeyViolation as e:
            # 외래 키는 반납 여부를 모른다. 대여 기록이 하나라도 남으면 막는다. 바로 위에서 반납된 기록을 지웠으므로
            # 여기서 남은 것은 반납되지 않은 대여다(규칙 검사를 지나친 경우의 마지막 방어). 다른 외래 키면 그대로 올린다
            if e.diag.constraint_name != RENTAL_BOOK_FK:
                raise
            raise BookHasActiveRentals(f"책 {book_id}번은 반납되지 않은 대여가 있어서 지울 수 없습니다(DB 외래 키)") from e

    # --- 회원과 대여 ---
    def get_member(self, member_id: int) -> Member | None:
        row = self._q(f"SELECT {MEMBER_SELECT} FROM members WHERE id = %s" + self._lock_clause(),
                      (member_id,)).fetchone()
        return None if row is None else Member(**row)

    def get_member_for_auth(self, member_id: int) -> Member | None:
        # 대여 잠금 실험(lock_mode=none)과 분리한다. 정지와 발급이 겹칠 때 한쪽이 기다리게 하려면 항상 잠가야 한다
        row = self._q(f"SELECT {MEMBER_SELECT} FROM members WHERE id = %s FOR UPDATE", (member_id,)).fetchone()
        return None if row is None else Member(**row)

    def count_active_by_book(self, book_id: int) -> int:
        return self._q("SELECT count(*) AS n FROM rentals WHERE book_id = %s AND NOT returned",
                       (book_id,)).fetchone()["n"]

    def count_active_by_member(self, member_id: int) -> int:
        return self._q("SELECT count(*) AS n FROM rentals WHERE member_id = %s AND NOT returned",
                       (member_id,)).fetchone()["n"]

    def add_rental(self, book_id: int, member_id: int) -> Rental:
        try:
            row = self._q("INSERT INTO rentals (book_id, member_id) VALUES (%s, %s) RETURNING id",
                          (book_id, member_id)).fetchone()
        except errors.CheckViolation as e:
            raise _from_check(e) from e
        return Rental(row["id"], book_id, member_id, False)

    def get_rental(self, rental_id: int) -> Rental | None:
        row = self._q("SELECT id, book_id, member_id, returned FROM rentals WHERE id = %s", (rental_id,)).fetchone()
        return None if row is None else Rental(**row)

    def mark_returned(self, rental_id: int) -> None:
        self._q("UPDATE rentals SET returned = TRUE WHERE id = %s AND NOT returned", (rental_id,))

    # --- 회원의 대여 목록(5단계 N+1 실험의 JOIN 방식만 남겼다) ---
    def list_rentals_with_titles(self, member_id: int) -> list[tuple[Rental, str]]:
        rows = self._q("""SELECT r.id, r.book_id, r.member_id, r.returned, b.title
                          FROM rentals r JOIN books b ON b.id = r.book_id
                          WHERE r.member_id = %s ORDER BY r.id""", (member_id,))
        return [(Rental(r["id"], r["book_id"], r["member_id"], r["returned"]), r["title"]) for r in rows]


    # --- 6단계: 계정 ---
    def find_credentials(self, email: str) -> tuple[Member, str] | None:
        row = self._q(f"SELECT {MEMBER_SELECT}, password_hash FROM members "
                      "WHERE lower(email) = lower(%s) AND password_hash IS NOT NULL", (email,)).fetchone()
        if row is None:
            return None
        stored = row.pop("password_hash")
        return Member(**row), stored

    def pin_api_version(self, member_id: int, default: str) -> str:
        """8단계: 계정에 고정된 API 버전을 돌려준다. 없으면 default 로 고정하고 그 값을 돌려준다.
        - 이미 고정돼 있으면 읽기만 한다(요청마다 행을 고쳐 쓰지 않게)
        - 고정이 없을 때의 쓰기는 COALESCE 한 문장이다. 같은 회원의 첫 요청 두 개가 동시에 오면 뒤 요청의 UPDATE 는
          앞 트랜잭션이 끝날 때까지 행 잠금을 기다린 뒤 새 값을 보고 COALESCE 를 다시 계산하므로(READ COMMITTED), 한 값으로 정해진다"""
        row = self._q("SELECT api_version FROM members WHERE id = %s", (member_id,)).fetchone()
        if row is None:
            return default
        if row["api_version"] is not None:
            return row["api_version"]
        row = self._q("UPDATE members SET api_version = COALESCE(api_version, %s) WHERE id = %s RETURNING api_version",
                      (default, member_id)).fetchone()
        return row["api_version"] if row else default

    def set_suspended(self, member_id: int, suspended: bool) -> None:
        self._q("UPDATE members SET suspended = %s WHERE id = %s", (suspended, member_id))

    # --- 6단계: 세션, 새로 고침 토큰, 차단 목록 ---
    def add_session(self, token_hash: str, member_id: int, expires_at: datetime, kind: str) -> None:
        self._q("INSERT INTO sessions (token_hash, member_id, kind, expires_at) VALUES (%s, %s, %s, %s)",
                (token_hash, member_id, kind, expires_at))

    def find_session(self, token_hash: str, kind: str, now: datetime) -> Member | None:
        row = self._q(f"""SELECT {MEMBER_SELECT_M} FROM sessions s JOIN members m ON m.id = s.member_id
                          WHERE s.token_hash = %s AND s.kind = %s AND s.expires_at > %s""",
                      (token_hash, kind, now)).fetchone()
        return None if row is None else Member(**row)

    def take_session(self, token_hash: str, kind: str, now: datetime) -> Member | None:
        row = self._q("DELETE FROM sessions WHERE token_hash = %s AND kind = %s AND expires_at > %s "
                      "RETURNING member_id", (token_hash, kind, now)).fetchone()
        return None if row is None else self.get_member(row["member_id"])

    def delete_session(self, token_hash: str, member_id: int | None = None) -> None:
        if member_id is None:
            self._q("DELETE FROM sessions WHERE token_hash = %s", (token_hash,))
        else:
            self._q("DELETE FROM sessions WHERE token_hash = %s AND member_id = %s", (token_hash, member_id))

    def delete_sessions_of(self, member_id: int) -> int:
        return self._q("DELETE FROM sessions WHERE member_id = %s", (member_id,)).rowcount

    def deny_token(self, jti: str, expires_at: datetime) -> None:
        self._q("INSERT INTO token_denylist (jti, expires_at) VALUES (%s, %s) ON CONFLICT (jti) DO NOTHING",
                (jti, expires_at))

    def is_token_denied(self, jti: str) -> bool:
        return self._q("SELECT 1 FROM token_denylist WHERE jti = %s", (jti,)).fetchone() is not None


def _book(row: dict) -> Book:
    return Book(row["id"], row["title"], row["author"], row["isbn"], row["copies"], row["created_at"],
                row["version"], row["updated_at"])


def _duplicate_isbn(e: psycopg.Error, isbn: str) -> Exception:
    if e.diag.constraint_name != ISBN_UNIQUE:
        return e
    # 실패한 문장 뒤에는 트랜잭션이 취소 상태라 기존 책 번호를 다시 조회할 수 없다. 그래서 isbn 만 담는다
    return DuplicateIsbn(f"ISBN {isbn}은 이미 다른 책이 쓰고 있습니다(DB 고유 제약조건)", isbn=isbn)


def _from_check(e: psycopg.Error) -> Exception:
    name = e.diag.constraint_name
    make = CHECK_ERRORS.get(name)
    return make() if make else e
