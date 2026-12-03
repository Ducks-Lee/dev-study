"""22단계 HTTP 계약 시험: 대여 서비스의 이벤트 목록 주소(GET /internal/admin/events). 관리 토큰, 번호로 이어 읽기, 잘못된 값."""

import unittest

from split.events import envelope as E
from split.kernel.internal_token import issue
from split.readmodel import domain as D
from test_consist_http import Wired, h
from test_split_http import INTERNAL


def admin():
    # 토큰은 수명이 짧다. 모듈을 불러올 때 한 번 만들면 전체 시험이 길게 돌 때 만료된다. 부를 때마다 새로 만든다
    return {"Authorization": f"Bearer {issue(INTERNAL, 'experiment', 'rental-admin')}"}


class EventFeed(unittest.TestCase):
    def setUp(self):
        self.w = Wired()
        c = self.w.client
        a = c.post("/rentals", json={"book_id": 1}, headers=h(7)).json()["id"]           # 생김(확정)
        c.post("/rentals", json={"book_id": 2, "price": 1000}, headers=h(8))             # 결제 대기 → 사가 → 확정
        self.w.drive()
        c.post(f"/rentals/{a}/return", headers=h(7))                                      # 반납

    def test_needs_admin_token(self):
        self.assertEqual(self.w.client.get("/internal/admin/events").status_code, 401)
        user = self.w.client.get("/internal/admin/events", headers=h(7))
        self.assertEqual(user.status_code, 401)

    def test_pages_follow_next_after_and_rebuild_matches(self):
        got, after = [], 0
        while True:
            body = self.w.client.get("/internal/admin/events", params={"after": after, "limit": 1}, headers=admin()).json()
            if not body["events"]:
                self.assertEqual(body["next_after"], after)          # 더 없으면 같은 번호를 돌려준다
                break
            got += body["events"]
            after = body["next_after"]
        self.assertEqual([e["type"] for e in got], ["rental.created", "rental.confirmed", "rental.returned"])
        rows, board = {}, {}
        for e in got:
            f = E.upcast(e)
            change = D.decide("version", rows.get(f.rental_id), f)
            if change.applied:
                rows[f.rental_id] = change.row
                for m, d in change.deltas:
                    board[m] = board.get(m, 0) + d
        truth = {rid: (m, s) for rid, (m, s) in self.w.repo.truth().items()}
        self.assertEqual({rid: (r.member_id, r.status) for rid, r in rows.items()}, truth)
        want = {}
        for m, s in truth.values():
            want[m] = want.get(m, 0) + (1 if s in D.BORROWING else 0)
        self.assertEqual({m: n for m, n in board.items() if n}, {m: n for m, n in want.items() if n})
        self.assertEqual(want.get(8), 1)                                   # 결제를 거쳐 확정된 대여 하나가 남아 있다

    def test_bad_page_values_are_422(self):
        for params in ({"after": -1}, {"limit": 0}, {"limit": 1001}):
            self.assertEqual(self.w.client.get("/internal/admin/events", params=params, headers=admin()).status_code, 422, params)


if __name__ == "__main__":
    unittest.main()
