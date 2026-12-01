"""HTTP 캐시 도구 시험(9단계): ETag 읽기와 비교, HTTP 날짜, 조건 확인 순서. 서버와 DB 없이 함수만 부른다.

기대값은 RFC 9110 원문에서 옮겼다. 강한·약한 비교 표는 8.8.3.2절의 표 3, 확인 순서는 13.2.2절이다.

실행 (s09_cache_ratelimit 폴더에서): python -W ignore -m unittest test_http_cache -v
"""

import unittest
from datetime import datetime, timedelta, timezone

from layered import http_cache as hc
from layered.http_cache import ANY, FAILED, NOT_MODIFIED, PROCEED, EntityTag, Validators

T0 = datetime(2026, 12, 1, 9, 0, 0, 500_000, tzinfo=timezone.utc)  # 초 아래가 있는 수정 시각


class ParseEtags(unittest.TestCase):
    def test_single_list_star(self):
        self.assertEqual(hc.parse_etags('"a"'), [EntityTag(False, "a")])
        self.assertEqual(hc.parse_etags('W/"a", "b"'), [EntityTag(True, "a"), EntityTag(False, "b")])
        self.assertEqual(hc.parse_etags(" * "), ANY)
        self.assertEqual(hc.parse_etags('""'), [EntityTag(False, "")])  # 빈 ETag 도 문법에 맞다(RFC 9110 8.8.3 예시)
        self.assertIsNone(hc.parse_etags(None))

    def test_empty_list_items_are_allowed(self):
        """목록 문법(#rule)은 빈 항목을 허용한다: '"a", , "b"'."""
        self.assertEqual([t.opaque for t in hc.parse_etags('"a", , "b",')], ["a", "b"])

    def test_invalid(self):
        for bad in ('"abc', 'abc', '"a" "b"', '*, "a"', 'w/"a"', '"a\\"b"', '"a\x00"', '"a\tb"', ",", "", '"' + "a" * 9000 + '"'):
            with self.subTest(bad=bad[:20]):
                with self.assertRaises(ValueError):
                    hc.parse_etags(bad)

    def test_comparison_table(self):
        """RFC 9110 8.8.3.2 표 3."""
        w1, w2, s1 = EntityTag(True, "1"), EntityTag(True, "2"), EntityTag(False, "1")
        cases = [(w1, w1, False, True), (w1, w2, False, False), (w1, s1, False, True), (s1, s1, True, True)]
        for a, b, strong, weak in cases:
            with self.subTest(a=str(a), b=str(b)):
                self.assertEqual(hc.strong_match(a, b), strong)
                self.assertEqual(hc.weak_match(a, b), weak)


class HttpDates(unittest.TestCase):
    def test_format_is_imf_fixdate(self):
        self.assertEqual(hc.http_date(datetime(1994, 11, 6, 8, 49, 37, tzinfo=timezone.utc)), "Sun, 06 Nov 1994 08:49:37 GMT")
        kst = timezone(timedelta(hours=9))
        self.assertEqual(hc.http_date(datetime(1994, 11, 6, 17, 49, 37, tzinfo=kst)), "Sun, 06 Nov 1994 08:49:37 GMT")

    def test_three_formats(self):
        """RFC 9110 5.6.7: 받는 쪽은 세 형식을 모두 읽어야 한다."""
        want = datetime(1994, 11, 6, 8, 49, 37, tzinfo=timezone.utc)
        now = datetime(2026, 12, 1, tzinfo=timezone.utc)
        for text in ("Sun, 06 Nov 1994 08:49:37 GMT", "Sunday, 06-Nov-94 08:49:37 GMT", "Sun Nov  6 08:49:37 1994"):
            with self.subTest(text=text):
                self.assertEqual(hc.parse_http_date(text, now), want)

    def test_leap_second_is_read(self):
        """RFC 9110 5.6.7 은 초 자리에 60(윤초)을 허용한다. datetime 은 60초를 담지 못해 59초로 읽는다."""
        want = datetime(2016, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
        now = datetime(2026, 12, 1, tzinfo=timezone.utc)
        for text in ("Sat, 31 Dec 2016 23:59:60 GMT", "Saturday, 31-Dec-16 23:59:60 GMT", "Sat Dec 31 23:59:60 2016"):
            with self.subTest(text=text):
                self.assertEqual(hc.parse_http_date(text, now), want)
        self.assertIsNone(hc.parse_http_date("Sat, 31 Dec 2016 23:59:61 GMT"))

    def test_invalid_dates_are_none(self):
        for bad in ("yesterday", "Sun, 06 Nov 1994 08:49:37 +0900", "Sun, 31 Feb 1994 08:49:37 GMT", "Sun, 06 Xyz 1994 08:49:37 GMT",
                    "Sun, 06 Nov 1994 08:49:37 GMT, Mon, 07 Nov 1994 08:49:37 GMT", "", "\x00", "a" * 1000, None):
            with self.subTest(bad=str(bad)[:30]):
                self.assertIsNone(hc.parse_http_date(bad))


class Evaluate(unittest.TestCase):
    cur = Validators(EntityTag(False, "v2"), T0)

    def ev(self, method: str, **headers) -> str:
        return hc.evaluate(method, {k.replace("_", "-").lower(): v for k, v in headers.items()}, self.cur)

    def test_if_none_match_get(self):
        self.assertEqual(self.ev("GET", if_none_match='"v2"'), NOT_MODIFIED)
        self.assertEqual(self.ev("GET", if_none_match='W/"v2"'), NOT_MODIFIED)  # 약한 비교
        self.assertEqual(self.ev("GET", if_none_match='"v1"'), PROCEED)
        self.assertEqual(self.ev("GET", if_none_match="*"), NOT_MODIFIED)
        self.assertEqual(self.ev("GET", if_none_match='"v2'), PROCEED)  # 읽을 수 없으면 "목록이 아님" → 조건 참 → 처리

    def test_if_none_match_wins_over_if_modified_since(self):
        """RFC 9110 13.1.3: If-None-Match 가 있으면 If-Modified-Since 는 무시한다."""
        later = hc.http_date(T0 + timedelta(days=1))
        self.assertEqual(self.ev("GET", if_none_match='"v1"', if_modified_since=later), PROCEED)

    def test_if_modified_since_second_resolution(self):
        same_second = hc.http_date(T0)  # 초 아래(0.5초)가 잘린 값
        self.assertEqual(self.ev("GET", if_modified_since=same_second), NOT_MODIFIED)
        self.assertEqual(self.ev("GET", if_modified_since=hc.http_date(T0 - timedelta(seconds=1))), PROCEED)
        self.assertEqual(self.ev("GET", if_modified_since="not a date"), PROCEED)
        self.assertEqual(self.ev("PATCH", if_modified_since=same_second), PROCEED)  # GET, HEAD 가 아니면 무시

    def test_if_match_strong_only(self):
        self.assertEqual(self.ev("PATCH", if_match='"v2"'), PROCEED)
        self.assertEqual(self.ev("PATCH", if_match='"v1", "v2"'), PROCEED)
        self.assertEqual(self.ev("PATCH", if_match='W/"v2"'), FAILED)  # 강한 비교: 약한 ETag 는 늘 다르다
        self.assertEqual(self.ev("PATCH", if_match="*"), PROCEED)
        self.assertEqual(self.ev("PATCH", if_match='"v2'), FAILED)  # 읽을 수 없으면 조건 거짓
        self.assertEqual(hc.evaluate("PATCH", {"if-match": "*"}, None), FAILED)  # 지금 표현이 없음

    def test_if_unmodified_since_only_without_if_match(self):
        before = hc.http_date(T0 - timedelta(seconds=1))
        self.assertEqual(self.ev("PATCH", if_unmodified_since=before), FAILED)
        self.assertEqual(self.ev("PATCH", if_unmodified_since=hc.http_date(T0)), PROCEED)
        self.assertEqual(self.ev("PATCH", if_match='"v2"', if_unmodified_since=before), PROCEED)  # If-Match 가 있으면 무시

    def test_too_long_condition_is_not_ignored(self):
        """RFC 9110 5.4: 처리하지 않을 만큼 긴 헤더는 무시하지 않고 4xx 로 답한다. evaluate 가 ConditionTooLong 을 그대로 올린다."""
        long = '"' + "a" * 9000 + '"'
        for name in ("If-Match", "If-None-Match"):
            with self.subTest(name=name):
                with self.assertRaises(hc.ConditionTooLong):
                    self.ev("GET", **{name.replace("-", "_"): long})

    def test_if_none_match_on_write_is_412(self):
        self.assertEqual(self.ev("PUT", if_none_match="*"), FAILED)
        self.assertEqual(self.ev("PUT", if_none_match='"v2"'), FAILED)
        self.assertEqual(self.ev("PUT", if_none_match='"v1"'), PROCEED)

    def test_repeated_headers_are_joined(self):
        """같은 이름이 여러 줄이면 쉼표로 이은 값이다. 날짜 헤더가 둘이면 올바른 날짜가 아니므로 무시한다."""
        class Multi(dict):
            def getlist(self, name):
                return self.get(name, [])
        self.assertEqual(hc.evaluate("GET", Multi({"if-none-match": ['"x"', '"v2"']}), self.cur), NOT_MODIFIED)
        self.assertEqual(hc.evaluate("GET", Multi({"if-modified-since": [hc.http_date(T0)] * 2}), self.cur), PROCEED)


class EtagMakers(unittest.TestCase):
    def test_version_etag_changes_with_version_and_identity(self):
        a = hc.version_etag(1, T0)
        self.assertNotEqual(a, hc.version_etag(2, T0))
        self.assertNotEqual(a, hc.version_etag(1, T0 + timedelta(microseconds=1)))  # 번호가 다시 쓰여도(다른 등록 시각) 겹치지 않는다
        self.assertFalse(a.weak)

    def test_body_etag_is_strong_and_content_based(self):
        self.assertEqual(hc.body_etag(b"abc"), hc.body_etag(b"abc"))
        self.assertNotEqual(hc.body_etag(b"abc"), hc.body_etag(b"abd"))
        self.assertFalse(hc.body_etag(b"abc").weak)
        self.assertRegex(str(hc.body_etag(b"abc")), r'^"[A-Za-z0-9_-]{22}"$')

    def test_summary_etag_is_weak_and_includes_shape(self):
        a = hc.summary_etag(1, 4, T0, 4)
        self.assertTrue(a.weak)
        self.assertNotEqual(a.opaque, hc.summary_etag(2, 4, T0, 4).opaque)  # 같은 데이터라도 응답 모양이 다르면 다르다

    def test_cache_control(self):
        self.assertEqual(hc.cache_control(0), "no-cache")
        self.assertEqual(hc.cache_control(60), "max-age=60")


if __name__ == "__main__":
    unittest.main()
