"""22단계 PostgreSQL 시험: 대여 이벤트의 판 번호와 모양, 이벤트 목록(커밋 순서), 읽기 모델 저장소, 캐시 무효화 아웃박스.
api-lab PostgreSQL(5470)의 시험 전용 DB 를 쓴다(library_s24_split_rental_test, library_s24_split_readmodel_test, library_s24_test)."""

import threading
import time
import unittest
from unittest import mock

import psycopg
from psycopg_pool import ConnectionPool

from layered.book_cache import BookCache, CacheSettings, key_of
from layered.cache_memory import MemoryCacheStore
from layered.cache_outbox import CacheOutboxRelay
from layered.cache_policy import Ttl
from layered.domain import Principal
from layered.memory_repo import MemoryRepository
from layered.pg_repo import PgRepository
from layered.services import LibraryService
from pg_support import ensure_database, migrate, needs_pg
from split.events import envelope as E
from split.readmodel import domain as D
from split.readmodel.repo_pg import PgBoard, compare
from split.rental.repo_pg import PgRentalRepo
from test_split_pg import _url


def pool_for(suffix: str, size: int = 12) -> ConnectionPool:
    url = _url(suffix)
    ensure_database(url)
    return ConnectionPool(url, min_size=1, max_size=size, open=True)


@needs_pg
class RentalEvents(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pool = pool_for("rental")
        cls.repo = PgRentalRepo(cls.pool)
        cls.repo.ensure_schema()

    @classmethod
    def tearDownClass(cls):
        cls.pool.close()

    def setUp(self):
        self.repo.seed(books=5, members=3, rentals=0, stock=3)

    def payloads(self):
        return [e for _, e in self.repo.events_after(0, 100)]

    def test_each_change_raises_version_and_event_carries_it(self):
        _, r, _ = self.repo.create_rental(7, 1, 0)
        self.assertTrue(self.repo.return_rental(r.id))
        events = self.payloads()
        self.assertEqual([(e["type"], e["seq"], e["status"], e["v"]) for e in events],
                         [("rental.created", 1, "confirmed", 2), ("rental.returned", 2, "returned", 2)])
        self.assertEqual({E.upcast(e).member_id for e in events}, {7})

    def test_cancel_request_raises_version_without_event(self):
        # "취소 중"은 이벤트가 없지만 판은 오른다. 그래서 받는 쪽은 순번 빈칸을 기다리면 안 된다
        _, r, _ = self.repo.create_rental(7, 1, 0)
        self.repo.request_cancel(r.id)
        with self.pool.connection() as conn:
            self.assertEqual(conn.execute("SELECT version FROM rentals WHERE id = %s", (r.id,)).fetchone()[0], 2)
        self.assertEqual(len(self.payloads()), 1)

    def test_schema_3_narrow_has_no_member_id(self):
        repo3 = PgRentalRepo(self.pool, event_schema=3, expand=False)
        _, r, _ = repo3.create_rental(7, 2, 0)
        event = self.payloads()[-1]
        self.assertNotIn("member_id", event)
        self.assertEqual((event["v"], event["borrower_id"]), (3, 7))

    def test_feed_does_not_skip_an_earlier_id_that_commits_later(self):
        # 트랜잭션 B 가 먼저 시작해 트랜잭션 번호를 받고, A 가 그 뒤에 시작해 앞 번호(id)를 넣고 아직 커밋하지 않았다. 그 사이 B 가
        # 뒤 번호를 넣고 먼저 커밋한다. 번호만 보거나 "가장 오래된 진행 중 트랜잭션보다 앞선 것"만 보고 이어 읽으면 B 의 행을 먼저
        # 주고(next_after = B), A 가 커밋해도 다음 읽기에서 A 의 행이 나오지 않는다. 이어 읽기만으로 두 행을 모두 받아야 한다
        got, after = [], 0

        def page():
            nonlocal after
            rows = self.repo.events_after(after, 100)
            if rows:
                after = rows[-1][0]
            got.extend(e["rental_id"] for _, e in rows)

        with psycopg.connect(_url("rental")) as a, psycopg.connect(_url("rental")) as b:
            b.execute("SELECT pg_current_xact_id()")                                          # B: 먼저 트랜잭션 번호를 받음
            with a.cursor() as ca:
                self.repo._outbox(ca, E.make("rental.created", 1, 1, 7, 1, "confirmed"))       # A: 앞 번호, 아직 커밋 안 함

            def b_insert():
                with b.cursor() as cb:
                    self.repo._outbox(cb, E.make("rental.created", 2, 1, 8, 1, "confirmed"))
                b.commit()                                                                   # B: 뒤 번호
            t = threading.Thread(target=b_insert)
            t.start()

            def b_waits_for_lock():
                with psycopg.connect(_url("rental")) as c:
                    return c.execute("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted").fetchone()[0] >= 1
            deadline = time.monotonic() + 5
            while t.is_alive() and not b_waits_for_lock() and time.monotonic() < deadline:
                time.sleep(0.02)
            page()                                                                           # A 가 끝나기 전에 읽음(B 는 잠금을 기다리거나 이미 커밋)
            a.commit()
            t.join(10)
            self.assertFalse(t.is_alive())
        page()
        page()
        self.assertEqual(got, [1, 2])


class Compare(unittest.TestCase):
    def test_counts_rows_only_in_the_read_model(self):
        # 원본에 없는 대여가 읽기 모델에만 있어도 틀린 것으로 센다(한쪽만 보면 원본이 비었을 때 0 이 된다)
        self.assertEqual(compare({}, {1: (7, "returned")}, {})["wrong_rentals"], 1)
        self.assertEqual(compare({1: (7, "returned")}, {1: (7, "returned")}, {})["wrong_rentals"], 0)


@needs_pg
class Board(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pool = pool_for("readmodel", 20)
        cls.boards = {m: PgBoard(cls.pool, m) for m in D.MODES}
        for b in cls.boards.values():
            b.ensure_schema()

    @classmethod
    def tearDownClass(cls):
        cls.pool.close()

    def setUp(self):
        for b in self.boards.values():
            b.reset()

    def test_reordered_and_duplicated_events_only_version_is_right(self):
        stream = []
        for rid in range(1, 21):
            created = E.upcast(E.make("rental.created", rid, 1, rid % 5, 1, "confirmed"))
            returned = E.upcast(E.make("rental.returned", rid, 2, rid % 5, 1, "returned"))
            stream += [returned, created, created]        # 순서가 바뀌고, 생김은 두 번 온다
        truth = {rid: (rid % 5, "returned") for rid in range(1, 21)}
        result = {}
        for mode, board in self.boards.items():
            for fact in stream:
                board.apply(fact)
            result[mode] = compare(truth, board.rentals(), board.board())
        self.assertEqual(result["version"]["wrong_rentals"] + result["version"]["wrong_members"], 0)
        self.assertEqual(result["naive"]["wrong_rentals"], 20)
        self.assertEqual(result["dedupe"]["wrong_rentals"], 20)

    def test_concurrent_events_of_one_rental_are_serialized(self):
        # 같은 대여의 이벤트 여럿을 스레드 여럿이 동시에 적어도(빈 줄을 먼저 넣고 잠근다) 마지막 판만 남고 권수는 0 이다
        board = self.boards["version"]
        facts = [E.upcast(E.make("rental.created", 1, 1, 7, 1, "pending_payment")),
                 E.upcast(E.make("rental.confirmed", 1, 2, 7, 1, "confirmed")),
                 E.upcast(E.make("rental.returned", 1, 3, 7, 1, "returned"))] * 4
        barrier = threading.Barrier(len(facts))
        errors, reasons = [], []

        def go(f):
            barrier.wait()
            try:
                reasons.append(board.apply(f).reason)
            except Exception as e:          # 스레드 안의 예외는 join 이 알려 주지 않는다. 모아서 본문에서 확인한다
                errors.append(e)
        threads = [threading.Thread(target=go, args=(f,)) for f in facts]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(reasons), len(facts))                       # 12개 모두 처리됨(적음, 두 번, 늦은 것 중 하나)
        self.assertEqual(board.rentals(), {1: (7, "returned")})
        self.assertEqual(board.board().get(7, 0), 0)

    def test_dedupe_records_event_ids(self):
        board = self.boards["dedupe"]
        fact = E.upcast(E.make("rental.created", 1, 1, 7, 1, "confirmed"))
        self.assertTrue(board.apply(fact).applied)
        self.assertEqual(board.apply(fact).reason, "duplicate")
        self.assertEqual(board.board(), {7: 1})


def admin() -> Principal:
    return Principal(member_id=3, role="admin")


class CacheOutboxScenario:
    """커밋한 직후 서버가 죽어 "커밋 뒤 지우기"를 못 한 경우. 아웃박스가 없으면 옛 판이 캐시에 남고, 있으면 중계가 지운다."""

    def make_repo(self):
        raise NotImplementedError

    def setUp(self):
        self.repo = self.make_repo()
        self.store = MemoryCacheStore()
        self.cache = BookCache(self.store, CacheSettings(Ttl(60, 0.0), protect="none"))

    def change_and_die(self, outbox: bool):
        lib = LibraryService(self.repo, book_cache=self.cache, cache_outbox=outbox)
        old = lib.get_book(1)                              # 캐시를 데운다(1판)
        with mock.patch.object(lib, "_after_commit", lambda *a: None):   # 커밋 직후 죽었다: 지우기를 못 보냈다
            lib.change_book(admin(), 1, {"title": "고친 제목"})
        return lib, old

    def test_without_outbox_old_version_stays_in_cache(self):
        lib, old = self.change_and_die(outbox=False)
        self.assertEqual(lib.get_book(1).title, old.title)              # 수명이 끝날 때까지 옛 제목
        self.assertEqual(self.repo.pending_cache_invalidations(), 0)

    def test_with_outbox_relay_removes_old_version(self):
        lib, old = self.change_and_die(outbox=True)
        self.assertEqual(self.repo.pending_cache_invalidations(), 1)
        self.assertEqual(lib.get_book(1).title, old.title)              # 중계가 돌기 전에는 아직 옛 값
        relay = CacheOutboxRelay(self.repo, self.cache)
        self.assertEqual(relay.run_once(), 1)
        self.assertEqual(self.repo.pending_cache_invalidations(), 0)
        self.assertEqual(lib.get_book(1).title, "고친 제목")

    def test_relay_keeps_rows_while_store_is_down(self):
        self.change_and_die(outbox=True)
        with mock.patch.object(self.store, "invalidate", side_effect=RuntimeError("저장소 없음")):
            self.assertEqual(CacheOutboxRelay(self.repo, self.cache).run_once(), 0)
        self.assertEqual(self.repo.pending_cache_invalidations(), 1)

    def test_rolled_back_change_leaves_no_row(self):
        # 무효화 줄을 적은 "뒤에" 트랜잭션이 실패하면 그 줄도 함께 되돌려진다(입력 검증에서 먼저 막히는 실패가 아니라)
        lib = LibraryService(self.repo, book_cache=self.cache, cache_outbox=True)
        real = self.repo.add_cache_invalidation

        def add_then_fail(*a):
            real(*a)
            raise RuntimeError("줄을 적은 뒤 실패")
        with mock.patch.object(self.repo, "add_cache_invalidation", side_effect=add_then_fail):
            with self.assertRaises(RuntimeError):
                lib.change_book(admin(), 1, {"title": "되돌릴 제목"})
        self.assertEqual(self.repo.pending_cache_invalidations(), 0)
        with self.repo.transaction():
            self.assertNotEqual(self.repo.get_book(1).title, "되돌릴 제목")

    def test_delete_records_deleted_marker(self):
        lib = LibraryService(self.repo, book_cache=self.cache, cache_outbox=True)
        lib.get_book(3)
        with mock.patch.object(lib, "_after_commit", lambda *a: None):
            lib.delete_book(admin(), 3)
        CacheOutboxRelay(self.repo, self.cache).run_once()
        self.assertTrue(self.store.get(key_of(3)).is_tombstone)


class CacheOutboxMemory(CacheOutboxScenario, unittest.TestCase):
    def make_repo(self):
        repo = MemoryRepository()
        repo.reset()
        return repo


@needs_pg
class CacheOutboxPg(CacheOutboxScenario, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        migrate("head")

    def make_repo(self):
        repo = PgRepository(pool_size=2, pool_timeout=5)
        repo.reset()
        self.addCleanup(repo.close)
        return repo


if __name__ == "__main__":
    unittest.main()
