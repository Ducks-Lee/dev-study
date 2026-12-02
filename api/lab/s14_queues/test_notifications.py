"""14단계 단위 시험: 알림 작업의 업무 규칙(notifications.py). 저장소도 메일도 없다.

실행 (s14_queues 폴더에서): python -m unittest test_notifications -v
"""

import unittest
from datetime import datetime, timedelta, timezone

from layered import notifications as n

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


def job(attempts=1, max_attempts=5, kind="due_reminder"):
    return n.Job(7, kind, "due-reminder:3:2026-12-02", 1, 3, {"template": kind}, n.RUNNING, attempts, max_attempts, NOW)


class Keys(unittest.TestCase):
    def test_keys_are_per_rental_and_due_date(self):
        self.assertEqual(n.confirmation_key(3), "rental-confirmation:3")
        self.assertEqual(n.reminder_key(3, NOW), "due-reminder:3:2026-12-01")
        self.assertNotEqual(n.reminder_key(3, NOW), n.reminder_key(3, NOW + timedelta(days=7)))  # 기한을 늘리면 새 알림
        self.assertEqual(n.notice_key(3, NOW), "due-notice:3:2026-12-01")                       # 회원이 누른 안내는 열쇠가 다르다
        seoul = timezone(timedelta(hours=9))
        self.assertEqual(n.reminder_key(3, datetime(2026, 12, 2, 1, 0, tzinfo=seoul)), "due-reminder:3:2026-12-01")  # UTC 날짜

    def test_message_id_is_stable_and_distinct(self):
        a, b = n.message_id("rental-confirmation:3"), n.message_id("rental-confirmation:4")
        self.assertEqual(a, n.message_id("rental-confirmation:3"))
        self.assertNotEqual(a, b)
        self.assertRegex(a, r"^<[0-9a-f]{32}@library\.invalid>$")

    def test_due_and_window(self):
        self.assertEqual(n.due_at(NOW), NOW + timedelta(days=14))
        self.assertEqual(n.reminder_window(NOW), (NOW, NOW + timedelta(days=1)))


class Render(unittest.TestCase):
    def test_reminder(self):
        mail = n.render("due_reminder", {"template": "due_reminder"}, "김민준", "a@example.com", "책", NOW, "k")
        self.assertEqual((mail.to, mail.message_id, mail.headers["X-Library-Job"]), ("a@example.com", n.message_id("k"), "k"))
        self.assertIn("2026-12-01", mail.body)
        self.assertIn("내일", mail.subject)
        notice = n.render("due_reminder", {"template": "due_reminder", "manual": True}, "김민준", "a@example.com", "책", NOW, "k")
        self.assertNotIn("내일", notice.subject)

    def test_bad_payload_is_invalid(self):
        for kind, payload, email in (("unknown", {}, "a@example.com"),
                                     ("due_reminder", {"template": "rental_confirmation"}, "a@example.com"),
                                     ("due_reminder", {}, "not-an-address"),
                                     ("due_reminder", {}, "a@example.com\r\nBcc: x@example.com")):
            with self.subTest(kind=kind, payload=payload, email=email), self.assertRaises(n.InvalidPayload):
                n.render(kind, payload, "이름", email, "책", NOW, "k")


class Retry(unittest.TestCase):
    def test_backoff_full_jitter_bounds(self):
        self.assertEqual(n.backoff(1, 1.0, 60.0, rng=lambda: 1.0), 1.0)
        self.assertEqual(n.backoff(4, 1.0, 60.0, rng=lambda: 1.0), 8.0)
        self.assertEqual(n.backoff(10, 1.0, 60.0, rng=lambda: 1.0), 60.0)  # 상한
        self.assertEqual(n.backoff(4, 1.0, 60.0, rng=lambda: 0.0), 0.0)
        with self.assertRaises(ValueError):
            n.backoff(0, 1.0, 60.0)

    def test_after_failure(self):
        self.assertEqual(n.after_failure(job(1), True, NOW, 1, 60, lambda: 1.0), n.AfterFailure(n.DEAD, None))   # 영구 실패
        self.assertEqual(n.after_failure(job(5, 5), False, NOW, 1, 60, lambda: 1.0), n.AfterFailure(n.DEAD, None))  # 시도 다 씀
        self.assertEqual(n.after_failure(job(2, 5), False, NOW, 1, 60, lambda: 1.0),
                         n.AfterFailure(n.QUEUED, NOW + timedelta(seconds=2)))

    def test_short_error_keeps_only_type(self):
        self.assertEqual(n.short_error(RuntimeError("받는 사람 a@example.com 거절")), "RuntimeError")


if __name__ == "__main__":
    unittest.main()
