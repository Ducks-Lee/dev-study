"""커서 시험: 도메인 규칙(커서 내용 검사)과 인프라(서명한 문자열로 바꾸기)를 DB와 서버 없이 본다.

- CursorRules: domain.make_cursor, domain.read_cursor (도메인 계층)
- HmacCodec:   cursor_codec.HmacCursorCodec (인프라 계층)

실행 (s09_cache_ratelimit 폴더에서): python -W ignore -m unittest test_cursor -v
"""

import base64
import json
import secrets
import unittest
from datetime import datetime, timezone

from layered import domain
from layered.cursor_codec import MAX_CURSOR_LENGTH, HmacCursorCodec
from layered.domain import Book, BookFilter, InvalidCursor, Keyset, Sort

WHEN = datetime(2026, 1, 1, 9, 0, 0, 123456, tzinfo=timezone.utc)
BOOK = Book(42, "제목", "저자", "9791158391140", 1, WHEN)
NO_FILTER = BookFilter()


class CursorRules(unittest.TestCase):
    def test_round_trip_keeps_microseconds(self):
        sort = Sort.parse("-created_at")
        payload = json.loads(json.dumps(domain.make_cursor(NO_FILTER, sort, BOOK)))  # JSON 을 한 번 거쳐도
        self.assertEqual(domain.read_cursor(payload, NO_FILTER, sort), Keyset(WHEN, 42))

    def test_each_sort_field(self):
        for text, value in (("id", 42), ("-title", "제목"), ("created_at", WHEN)):
            with self.subTest(sort=text):
                sort = Sort.parse(text)
                self.assertEqual(domain.read_cursor(domain.make_cursor(NO_FILTER, sort, BOOK), NO_FILTER, sort),
                                 Keyset(value, 42))

    def test_other_sort_or_filter_rejected(self):
        payload = domain.make_cursor(NO_FILTER, Sort.parse("title"), BOOK)
        for filt, sort in ((NO_FILTER, Sort.parse("-title")), (NO_FILTER, Sort.parse("created_at")),
                           (BookFilter(author="저자"), Sort.parse("title")), (BookFilter(available=True), Sort.parse("title"))):
            with self.subTest(filt=filt, sort=sort), self.assertRaises(InvalidCursor):
                domain.read_cursor(payload, filt, sort)

    def test_wrong_shapes_rejected(self):
        """서명이 맞아도 내용 모양이 틀리면 거절한다. 그대로 SQL 에 넘기면 자료형 오류(500)가 날 수 있는 값들이다."""
        good = domain.make_cursor(NO_FILTER, Sort.parse("created_at"), BOOK)
        bad_payloads = [
            None, [], "x", {**good, "extra": 1}, {k: v for k, v in good.items() if k != "after"},
            {**good, "v": 2}, {**good, "after": "x"}, {**good, "after": [WHEN.isoformat()]},
            {**good, "after": ["오늘", 42]}, {**good, "after": ["2026-01-01T09:00:00", 42]},  # 시간대 없음
            {**good, "after": [WHEN.isoformat(), "42"]}, {**good, "after": [WHEN.isoformat(), 0]},
            {**good, "after": [WHEN.isoformat(), 2**63]}, {**good, "after": [WHEN.isoformat(), True]},
            {**good, "after": [12345, 42]},
            {**good, "v": True}, {**good, "v": 1.0}, {**good, "v": "1"},          # 버전 자료형
            {**good, "filter": {"author": None, "available": 0}},                  # 0 == False 지만 불리언이 아니다
            {**good, "filter": {"author": 5, "available": None}},
            {**good, "filter": {"author": None, "available": None, "x": 1}}, {**good, "filter": []},
            {**good, "sort": ["created_at"]},
        ]
        for payload in bad_payloads:
            with self.subTest(payload=payload), self.assertRaises(InvalidCursor):
                domain.read_cursor(payload, NO_FILTER, Sort.parse("created_at"))

    def test_wrong_shapes_for_id_and_title(self):
        id_sort, title_sort = Sort.parse("id"), Sort.parse("title")
        id_good = domain.make_cursor(NO_FILTER, id_sort, BOOK)
        title_good = domain.make_cursor(NO_FILTER, title_sort, BOOK)
        for payload, sort in (({**id_good, "after": [41, 42]}, id_sort),
                              ({**title_good, "after": ["", 42]}, title_sort),
                              ({**title_good, "after": ["가\x00", 42]}, title_sort),
                              ({**title_good, "after": ["가" * 201, 42]}, title_sort),
                              ({**title_good, "after": [7, 42]}, title_sort),
                              ({**id_good, "after": [42.0, 42]}, id_sort),           # 42.0 == 42 지만 정수가 아니다
                              ({**id_good, "after": [True, 1]}, id_sort),
                              ({**title_good, "after": ["\ud800", 42]}, title_sort)):  # UTF-8 로 바꿀 수 없는 글자
            with self.subTest(payload=payload), self.assertRaises(InvalidCursor):
                domain.read_cursor(payload, NO_FILTER, sort)

    def test_sort_parse(self):
        self.assertEqual(Sort.parse("-created_at"), Sort("created_at", True))
        self.assertEqual(Sort.parse("title").text, "title")
        for bad in ("isbn", "--id", "Title", "", "id "):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                Sort.parse(bad)


class HmacCodec(unittest.TestCase):
    def setUp(self):
        self.codec = HmacCursorCodec(secrets.token_bytes(32))
        self.payload = {"v": 1, "sort": "title", "filter": {"author": "저자", "available": None}, "after": ["제목", 42]}

    def test_round_trip_and_url_safe(self):
        token = self.codec.encode(self.payload)
        self.assertEqual(self.codec.decode(token), self.payload)
        self.assertRegex(token, r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$")  # 주소에 그대로 넣을 수 있는 글자만
        self.assertLess(len(token), MAX_CURSOR_LENGTH)

    def test_changed_body_rejected(self):
        """내용을 고쳐 다시 base64 로 만들어도 서명이 맞지 않는다."""
        body, sig = self.codec.encode(self.payload).split(".")
        forged = json.dumps({**self.payload, "after": ["제목", 1]}, separators=(",", ":")).encode()
        forged_body = base64.urlsafe_b64encode(forged).rstrip(b"=").decode()
        with self.assertRaises(InvalidCursor):
            self.codec.decode(forged_body + "." + sig)

    def test_changed_signature_bytes_rejected(self):
        """서명 바이트를 실제로 바꾼다(글자를 바꾸면 쓰지 않는 비트만 바뀌어 같은 바이트가 될 수 있다)."""
        body, sig = self.codec.encode(self.payload).split(".")
        raw = bytearray(base64.urlsafe_b64decode(sig + "=" * (-len(sig) % 4)))
        for i in (0, len(raw) // 2, len(raw) - 1):
            changed = bytearray(raw)
            changed[i] ^= 0x01
            forged_sig = base64.urlsafe_b64encode(bytes(changed)).rstrip(b"=").decode()
            with self.subTest(byte=i), self.assertRaises(InvalidCursor):
                self.codec.decode(body + "." + forged_sig)

    def test_non_canonical_spelling_rejected(self):
        """같은 바이트로 풀리지만 서버가 만든 표기와 다른 문자열(마지막 글자의 쓰지 않는 비트만 다름)을 거절한다.
        서명 부분은 32바이트라 43글자가 되고, 마지막 글자의 아래 2비트는 쓰지 않는다(RFC 4648 3.5절)."""
        token = self.codec.encode(self.payload)
        body, sig = token.split(".")
        same_bytes = base64.urlsafe_b64decode(sig + "=")
        alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
        others = [sig[:-1] + c for c in alphabet if c != sig[-1]
                  and base64.urlsafe_b64decode(sig[:-1] + c + "=") == same_bytes]
        self.assertEqual(len(others), 3)  # 쓰지 않는 2비트의 나머지 세 조합
        for other in others:
            with self.subTest(sig_end=other[-1]), self.assertRaises(InvalidCursor):
                self.codec.decode(body + "." + other)
        for padded in (token + "=", body + "==." + sig):
            with self.subTest(padded=padded[-3:]), self.assertRaises(InvalidCursor):
                self.codec.decode(padded)

    def test_other_key_rejected(self):
        """서버를 다시 켜서 키가 바뀌면 예전 커서는 쓸 수 없다."""
        with self.assertRaises(InvalidCursor):
            HmacCursorCodec(secrets.token_bytes(32)).decode(self.codec.encode(self.payload))

    def test_unreadable_strings_rejected(self):
        for bad in ("", "abc", ".", "abc.", ".abc", "a.b.c", "가나.다라", "!!!.???", "x" * (MAX_CURSOR_LENGTH + 1)):
            with self.subTest(bad=bad[:20]), self.assertRaises(InvalidCursor):
                self.codec.decode(bad)

    def test_signed_non_json_rejected(self):
        """서명은 맞지만 JSON 이 아닌 내용. 서명 키가 새거나 코드가 바뀐 경우를 흉내 낸다."""
        body = b"\xff\xfe not json"
        token = base64.urlsafe_b64encode(body).rstrip(b"=").decode() + "." + \
            base64.urlsafe_b64encode(self.codec._sign(body)).rstrip(b"=").decode()
        with self.assertRaises(InvalidCursor):
            self.codec.decode(token)

    def test_short_key_refused(self):
        with self.assertRaises(ValueError):
            HmacCursorCodec(b"short")


if __name__ == "__main__":
    unittest.main()
