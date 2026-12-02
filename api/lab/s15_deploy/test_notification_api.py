"""14단계 API 시험: 반납 알림 요청(202 + Location)과 작업 상태 조회, 대여 확인 메일의 세 방식(queue, inline, background).

메모리 저장소와 가짜 메일(MemoryMailer)을 쓴다. DB 가 없어도 돈다.

실행 (s15_deploy 폴더에서): python -W ignore -m unittest test_notification_api -v
"""

import logging
import unittest

from auth_fixtures import ADMIN, MEMBER1, MEMBER2, TYPE, bearer, login, make_client, make_services
from layered import main
from layered import notifications as n
from layered.memory_mailer import MemoryMailer
from layered.memory_repo import MemoryRepository
from layered.notification_service import NotificationService


class Base(unittest.TestCase):
    mode = "queue"

    def setUp(self):
        logging.getLogger("s04_problems").disabled = True
        self.repo = MemoryRepository()
        self.mailer = MemoryMailer()
        notices = NotificationService(self.repo, self.mailer, mode=self.mode)
        self.app = main.create_app("path")
        self.c = make_client(make_services(self.repo, notifications=notices, notify_mode=self.mode), self.app)
        self.member = bearer(login(self.c, MEMBER1)["access_token"])
        self.other = bearer(login(self.c, MEMBER2)["access_token"])
        self.admin = bearer(login(self.c, ADMIN)["access_token"])
        self.rental = self.c.post("/v2/rentals", json={"book_id": 1}, headers=self.member).json()["id"]

    def tearDown(self):
        logging.getLogger("s04_problems").disabled = False
        main.set_services(None)


class Reminders(Base):
    def test_accepted_with_location(self):
        res = self.c.post(f"/v2/rentals/{self.rental}/reminders", headers=self.member)
        self.assertEqual(res.status_code, 202, res.text)
        body = res.json()
        self.assertEqual(res.headers["location"], f"/v2/jobs/{body['id']}")
        self.assertEqual((body["kind"], body["status"], body["attempts"], body["rental_id"]),
                         ("due_reminder", "queued", 0, self.rental))
        self.assertNotIn("email", res.text)  # 받는 사람 주소는 응답에 넣지 않는다
        status = self.c.get(res.headers["location"], headers=self.member)
        self.assertEqual((status.status_code, status.json()["id"]), (200, body["id"]))

    def test_twice_returns_same_job(self):
        first = self.c.post(f"/v2/rentals/{self.rental}/reminders", headers=self.member).json()["id"]
        again = self.c.post(f"/v2/rentals/{self.rental}/reminders", headers=self.member)
        self.assertEqual((again.status_code, again.json()["id"]), (202, first))

    def test_v1_location_keeps_prefix(self):
        res = self.c.post(f"/v1/rentals/{self.rental}/reminders", headers=self.member)
        self.assertTrue(res.headers["location"].startswith("/v1/jobs/"))

    def test_foreign_is_404_and_admin_allowed(self):
        self.assertEqual(self.c.post(f"/v2/rentals/{self.rental}/reminders", headers=self.other).status_code, 404)
        job = self.c.post(f"/v2/rentals/{self.rental}/reminders", headers=self.admin).json()["id"]
        self.assertEqual(self.c.get(f"/v2/jobs/{job}", headers=self.other).status_code, 404)
        self.assertEqual(self.c.get(f"/v2/jobs/{job}", headers=self.admin).status_code, 200)
        self.assertEqual(self.c.get("/v2/jobs/999999", headers=self.admin).status_code, 404)

    def test_returned_rental_is_409(self):
        self.c.patch(f"/v2/rentals/{self.rental}", json={"returned": True}, headers=self.member)
        res = self.c.post(f"/v2/rentals/{self.rental}/reminders", headers=self.member)
        self.assertEqual((res.status_code, res.json()["type"]), (409, TYPE + "rental-already-returned"))

    def test_job_status_follows_worker(self):
        job = self.c.post(f"/v2/rentals/{self.rental}/reminders", headers=self.member).json()["id"]
        main.get_services().notifications.run_once("w1", limit=10)
        body = self.c.get(f"/v2/jobs/{job}", headers=self.member).json()
        self.assertEqual((body["status"], body["attempts"]), ("done", 1))
        self.assertIsNotNone(body["finished_at"])


class QueueMode(Base):
    def test_rent_enqueues_and_does_not_send(self):
        self.assertEqual(self.mailer.calls, 0)
        self.assertEqual(self.repo.job_counts(), {"queued": 1})


class InlineMode(Base):
    mode = "inline"

    def test_rent_sends_in_request(self):
        self.assertEqual(self.mailer.calls, 1)
        self.assertEqual(self.repo.jobs, {})
        self.assertIn(n.confirmation_key(self.rental), self.repo.sent)


class BackgroundMode(Base):
    mode = "background"

    def test_rent_sends_after_response(self):
        # TestClient 는 응답을 돌려주기 전에 백그라운드 작업까지 끝낸다. 실제 서버에서는 응답이 먼저 나간다(실험 2)
        self.assertEqual(self.mailer.calls, 1)
        self.assertEqual(self.repo.jobs, {})


if __name__ == "__main__":
    unittest.main()
