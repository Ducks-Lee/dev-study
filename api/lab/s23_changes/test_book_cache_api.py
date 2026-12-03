"""18단계: 책 캐시를 켠 앱을 API 로 시험한다(메모리 저장소, 메모리 캐시). DB 도 Redis 도 없이 돈다.

- 두 번째 읽기는 저장소에 가지 않는다(저장소 호출 수 query_count 로 센다)
- 고치면(PATCH) 바로 다음 읽기가 새 값과 새 ETag 를 준다
- 지우면(DELETE) 404 이고, 지운 뒤 캐시에 옛 책이 남지 않는다
- 없는 책(404)은 캐시하지 않는다
- /_debug/reset 이 캐시도 비운다
- /metrics 에 book_cache_events_total 이 나온다

실행 (s19_scale 폴더에서): python -W ignore -m unittest test_book_cache_api -v
"""

import dataclasses
import logging
import unittest

from auth_fixtures import ADMIN, bearer, login, make_client, make_services
from layered import main
from layered.book_cache import BookCache, CacheSettings
from layered.cache_memory import MemoryCacheStore
from layered.cache_policy import Ttl
from layered.memory_repo import MemoryRepository


class CachedBooks(unittest.TestCase):
    def setUp(self):
        logging.getLogger("s04_problems").disabled = True
        self.repo = MemoryRepository()
        self.s = make_services(self.repo)
        self.cache = BookCache(MemoryCacheStore(), CacheSettings(Ttl(60, 0.0), protect="lock"))
        self.s.library.book_cache = self.cache
        self.c = make_client(self.s)
        self.admin = bearer(login(self.c, ADMIN)["access_token"])

    def tearDown(self):
        logging.getLogger("s04_problems").disabled = False
        self.cache.close()
        main.set_services(None)

    def test_second_read_skips_repository(self):
        self.c.get("/v2/books/1")
        before = self.repo.query_count
        res = self.c.get("/v2/books/1")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.repo.query_count, before)
        self.assertGreaterEqual(self.cache.stats.snapshot()["hit"], 1)

    def test_patch_then_read_is_fresh(self):
        first = self.c.get("/v2/books/1")
        changed = self.c.patch("/v2/books/1", json={"title": "고친 제목"}, headers=self.admin)
        self.assertEqual(changed.status_code, 200, changed.text)
        again = self.c.get("/v2/books/1")
        self.assertEqual(again.json()["title"], "고친 제목")
        self.assertEqual(again.headers["etag"], changed.headers["etag"])
        self.assertNotEqual(again.headers["etag"], first.headers["etag"])
        self.assertGreaterEqual(self.cache.stats.snapshot()["invalidated"], 1)

    def test_fresh_request_skips_stale_cache(self):
        # 19단계 교차검토 13번 재현: 커밋 뒤 지우기가 빠지면(실패) 캐시에 옛 판이 남는다. 방금 쓴 사람의 요청(wants_fresh)은
        # 캐시를 건너뛰어 새 값을 받아야 한다
        self.c.get("/v2/books/1")
        self.cache.invalidate = lambda *args: None          # 지우기가 실패한 것처럼
        changed = self.c.patch("/v2/books/1", json={"title": "고친 제목"}, headers=self.admin)
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertNotEqual(self.c.get("/v2/books/1").json()["title"], "고친 제목")   # 표시 없는 요청: 캐시의 옛 판
        self.repo.wants_fresh = lambda kind: kind == "book"
        self.assertEqual(self.c.get("/v2/books/1").json()["title"], "고친 제목")      # 표시 있는 요청: 캐시를 건너뜀

    def test_fresh_request_does_not_trust_date_or_max_age(self):
        # 19단계 2회차 교차검토 4번 재현: 같은 초 안에 고치면 날짜(Last-Modified, 초 단위)가 그대로라 If-Modified-Since 만 보낸
        # 요청에 304 가 나간다(옛 본문을 계속 쓰게 된다). 표시 있는 요청은 날짜 조건을 믿지 않고, 응답도 max-age 없이 no-cache 로 준다
        self.s.http = dataclasses.replace(self.s.http, max_age=60)
        changed = self.c.patch("/v2/books/1", json={"title": "고친 제목"}, headers=self.admin)
        self.assertEqual(changed.status_code, 200, changed.text)
        same_second = changed.headers["last-modified"]        # 고치기 전 판이 같은 초였다면 클라이언트가 가진 날짜와 같다
        plain = self.c.get("/v2/books/1", headers={"If-Modified-Since": same_second})
        self.assertEqual((plain.status_code, plain.headers["cache-control"]), (304, "max-age=60"))   # 표시 없는 요청: 9단계 그대로
        self.repo.wants_fresh = lambda kind: kind == "book"
        fresh = self.c.get("/v2/books/1", headers={"If-Modified-Since": same_second})
        self.assertEqual(fresh.status_code, 200)
        self.assertEqual(fresh.json()["title"], "고친 제목")
        self.assertEqual(fresh.headers["cache-control"], "no-cache")
        # 판 번호 ETag 는 판마다 달라 믿을 수 있다: 같은 판이면 표시가 있어도 304
        again = self.c.get("/v2/books/1", headers={"If-None-Match": fresh.headers["etag"]})
        self.assertEqual((again.status_code, again.headers["cache-control"]), (304, "no-cache"))

    def test_delete_then_404(self):
        self.c.get("/v2/books/3")
        res = self.c.delete("/v2/books/3", headers=self.admin)
        self.assertIn(res.status_code, (200, 204), res.text)
        self.assertEqual(self.c.get("/v2/books/3").status_code, 404)
        entry = self.cache.store.get("book:3")
        self.assertTrue(entry is None or entry.is_tombstone)

    def test_missing_book_not_cached(self):
        self.assertEqual(self.c.get("/v2/books/999").status_code, 404)
        before = self.repo.query_count
        self.assertEqual(self.c.get("/v2/books/999").status_code, 404)
        self.assertGreater(self.repo.query_count, before)    # 404 는 캐시에 넣지 않아 다시 저장소를 본다

    def test_304_still_works(self):
        etag = self.c.get("/v2/books/1").headers["etag"]
        self.assertEqual(self.c.get("/v2/books/1", headers={"If-None-Match": etag}).status_code, 304)

    def test_debug_reset_clears_cache(self):
        self.c.get("/v2/books/1")
        self.assertIsNotNone(self.cache.store.get("book:1"))
        res = self.c.post("/_debug/reset", headers=self.admin)
        self.assertIn(res.status_code, (200, 204), res.text)
        self.assertIsNone(self.cache.store.get("book:1"))

    def test_metrics_show_cache_events(self):
        self.c.get("/v2/books/1")
        self.c.get("/v2/books/1")
        body = self.c.get("/metrics").text
        self.assertIn('book_cache_events_total{event="hit"}', body)
        self.assertIn('book_cache_events_total{event="db_load"}', body)


class Settings(unittest.TestCase):
    ENV = ("BOOKS_BOOK_CACHE", "BOOKS_BOOK_CACHE_TTL", "BOOKS_BOOK_CACHE_JITTER", "BOOKS_BOOK_CACHE_STALE",
           "BOOKS_BOOK_CACHE_PROTECT", "BOOKS_REDIS_TIMEOUT", "BOOKS_REDIS_BREAKER", "BOOKS_CACHE_ENV",
           "BOOKS_READ_LOCK", "BOOKS_REDIS_URL")

    def env(self, **values):
        from unittest import mock
        clean = {k: "" for k in self.ENV}
        clean.update(values)
        patcher = mock.patch.dict("os.environ", clean)
        patcher.start()
        self.addCleanup(patcher.stop)
        import os
        for k, v in clean.items():
            if v == "":
                os.environ.pop(k, None)

    def test_default_is_off(self):
        self.env()
        self.assertEqual(main.cache_settings_from_env().kind, "off")
        self.assertIsNone(main.build_book_cache(main.cache_settings_from_env()))

    def test_redis_defaults(self):
        self.env(BOOKS_BOOK_CACHE="redis", BOOKS_CACHE_ENV="test")
        cfg = main.cache_settings_from_env()
        self.assertEqual((cfg.redis_timeout, cfg.breaker, cfg.redis_url), (0.05, (5, 10.0), main.DEFAULT_REDIS_URL))

    def test_bad_values_stop_startup(self):
        bad = [dict(BOOKS_BOOK_CACHE="disk"), dict(BOOKS_BOOK_CACHE="memory", BOOKS_BOOK_CACHE_TTL="0"),
               dict(BOOKS_BOOK_CACHE="memory", BOOKS_BOOK_CACHE_JITTER="0.9"),
               dict(BOOKS_BOOK_CACHE="memory", BOOKS_BOOK_CACHE_PROTECT="swr"),       # 오래됨 구간 없이 swr
               dict(BOOKS_BOOK_CACHE="redis", BOOKS_REDIS_TIMEOUT="0"),
               dict(BOOKS_BOOK_CACHE="redis", BOOKS_REDIS_BREAKER="5"),
               dict(BOOKS_BOOK_CACHE="redis", BOOKS_REDIS_URL="http://x"),
               dict(BOOKS_BOOK_CACHE="redis", BOOKS_REDIS_URL="redis://localhost:nope/0"),  # 포트가 숫자가 아님
               dict(BOOKS_BOOK_CACHE="redis", BOOKS_REDIS_URL="redis://localhost:6390/x"),  # DB 번호가 숫자가 아님
               dict(BOOKS_BOOK_CACHE="redis", BOOKS_REDIS_URL="redis://localhost:6390/0?socket_timeout=1"),  # 시간 제한을 덮어씀
               dict(BOOKS_BOOK_CACHE="redis", BOOKS_CACHE_ENV="Bad Env"),
               dict(BOOKS_READ_LOCK="yes")]
        for values in bad:
            with self.subTest(values=values):
                self.env(**values)
                with self.assertRaises(RuntimeError) as caught:
                    main.cache_settings_from_env()
                self.assertNotIn("nope", str(caught.exception))   # 주소(비밀번호가 들 수 있다)를 오류 문장에 싣지 않는다

    def test_empty_redis_url_stops_startup(self):
        # 빈 값을 실습용 주소로 몰래 바꾸지 않는다(env() 는 빈 값을 "없음"으로 다루므로 따로 넣는다)
        import os
        self.env(BOOKS_BOOK_CACHE="redis")
        os.environ["BOOKS_REDIS_URL"] = ""
        with self.assertRaises(RuntimeError):
            main.cache_settings_from_env()


if __name__ == "__main__":
    unittest.main()
