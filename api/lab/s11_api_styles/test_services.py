"""응용 계층 시험(메모리 저장소): 권한, 화면 조립, 조회 수."""
import unittest

from library.clock import FixedClock
from library.domain import InvalidInput, NotFound, Unauthenticated, Viewer
from library.memory_repo import MemoryRepository
from library.seed import EXAMPLE_TODAY
from library.services import LibraryService

ME, OTHER, ADMIN = Viewer(1, "member"), Viewer(2, "member"), Viewer(5, "admin")


def service():
    repo = MemoryRepository()
    return LibraryService(repo, FixedClock(EXAMPLE_TODAY)), repo


class Permissions(unittest.TestCase):
    def test_owner_sees_own_rentals(self):
        svc, _ = service()
        self.assertEqual([r.id for r in svc.active_rentals(ME, 1)], [2, 3, 4])

    def test_other_member_gets_not_found_same_as_missing(self):
        svc, _ = service()
        with self.assertRaises(NotFound) as other:
            svc.active_rentals(OTHER, 1)
        with self.assertRaises(NotFound) as missing:
            svc.member(ADMIN, 999)
        self.assertEqual(str(other.exception), str(missing.exception))  # 남의 것과 없는 것이 같은 답

    def test_admin_sees_anyone(self):
        svc, _ = service()
        self.assertEqual(svc.member(ADMIN, 2).name, "이서연")

    def test_anonymous_needs_login(self):
        svc, _ = service()
        for call in (lambda: svc.member(None, 1), lambda: svc.home_screen(None, 1), lambda: svc.rental_events(None, 1)):
            with self.assertRaises(Unauthenticated):
                call()

    def test_public_book_without_login(self):
        svc, _ = service()
        self.assertEqual(svc.book(1).title, "김하늘의 책 1")


class HomeScreen(unittest.TestCase):
    def test_contents(self):
        svc, _ = service()
        h = svc.home_screen(ME, 1)
        self.assertEqual([(r.rental.id, r.overdue_days) for r in h.rentals], [(2, 11), (3, 0), (4, 3)])
        self.assertEqual(h.fee_total, 1400)
        self.assertEqual([v.book.id for v in h.recommendations], [3, 4, 8, 10, 11])
        self.assertEqual(h.rentals[1].book.author.name, "이도윤")

    def test_fixed_query_count_regardless_of_size(self):
        svc, repo = service()
        svc.home_screen(ME, 1, limit=20)
        self.assertEqual(repo.queries, 5)  # 회원, 대여, 책, 저자의 책, 저자

    def test_member_without_rentals(self):
        svc, repo = service()
        h = svc.home_screen(Viewer(3, "member"), 3)
        self.assertEqual((h.rentals, h.recommendations, h.fee_total), ([], [], 0))

    def test_same_recommendations_as_small_method(self):
        svc, _ = service()
        self.assertEqual([v.book for v in svc.home_screen(ME, 1, 7).recommendations], svc.recommendations(ME, 1, 7))


class Inputs(unittest.TestCase):
    def test_rejects_out_of_range(self):
        svc, _ = service()
        for call in (lambda: svc.book(0), lambda: svc.home_screen(ME, 1, 21), lambda: svc.list_books(0),
                     lambda: svc.list_books(101), lambda: svc.list_books(10, -1), lambda: svc.rental_events(ME, 1, -1),
                     lambda: svc.member(ME, 2_147_483_648)):
            with self.assertRaises(InvalidInput):
                call()


if __name__ == "__main__":
    unittest.main()
