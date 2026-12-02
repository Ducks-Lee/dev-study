"""14단계 단위 시험: 알림 작업의 업무 규칙(notifications.py). 저장소도 메일도 없다.

실행 (s15_deploy 폴더에서): python -m unittest test_notifications -v
"""

import unittest
from datetime import datetime, timedelta, timezone

from layered import notifications as n

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


def job(attempts=1, max_attempts=5, kind="due_reminder"):
    return n.Job(7, kind, "due-reminder:3:2026-12-02", 1, 3, {"template": kind}, n.RUNNING, attempts, max_attempts, NOW)


SEOUL = n.zone("Asia/Seoul")


def kst(y, mo, d, h=0, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=SEOUL)


def render(kind="due_reminder", payload=None, email="a@example.com", due=NOW, now=NOW, key="k"):
    return n.render(kind, payload if payload is not None else {"template": kind}, "김민준", email, "책", due, key, now, SEOUL)


class Keys(unittest.TestCase):
    def test_keys_are_per_rental_and_local_due_date(self):
        self.assertEqual(n.confirmation_key(3), "rental-confirmation:3")
        self.assertEqual(n.reminder_key(3, NOW, SEOUL), "due-reminder:3:2026-12-01")             # 한국 18:00
        self.assertNotEqual(n.reminder_key(3, NOW, SEOUL), n.reminder_key(3, NOW + timedelta(days=7), SEOUL))  # 기한을 늘리면 새 알림
        self.assertEqual(n.notice_key(3, NOW, SEOUL), "due-notice:3:2026-12-01")                 # 회원이 누른 안내는 열쇠가 다르다
        # 한국 12월 3일 00:30 기한은 UTC 로 12월 2일이지만 열쇠는 현지 날짜(12-03)다
        self.assertEqual(n.reminder_key(3, kst(2026, 12, 3, 0, 30), SEOUL), "due-reminder:3:2026-12-03")

    def test_key_changes_when_local_due_date_changes(self):
        # 2회차 교차검토 8번: UTC 날짜가 같은 두 기한(12-03 01:00Z 와 12-03 16:00Z)도 한국 날짜가 다르면(12-03, 12-04) 열쇠가 다르다
        a, b = datetime(2026, 12, 3, 1, 0, tzinfo=timezone.utc), datetime(2026, 12, 3, 16, 0, tzinfo=timezone.utc)
        self.assertNotEqual(n.reminder_key(1, a, SEOUL), n.reminder_key(1, b, SEOUL))
        # 같은 현지 날짜 안에서 시각만 바뀌면 열쇠는 그대로다(메일에 적는 것이 날짜뿐이다)
        self.assertEqual(n.reminder_key(1, kst(2026, 12, 3, 9), SEOUL), n.reminder_key(1, kst(2026, 12, 3, 20), SEOUL))

    def test_message_id_is_stable_and_distinct_per_env(self):
        a, b = n.message_id("rental-confirmation:3"), n.message_id("rental-confirmation:4")
        self.assertEqual(a, n.message_id("rental-confirmation:3"))
        self.assertNotEqual(a, b)
        self.assertRegex(a, r"^<[0-9a-f]{32}@library\.invalid>$")
        self.assertNotEqual(n.message_id("rental-confirmation:3", "library_s15"), n.message_id("rental-confirmation:3", "library_s15_test"))

    def test_env_name(self):
        self.assertEqual(n.check_env("library_s15"), "library_s15")
        for bad in ("", "Library", "a.b", "x" * 41, "a/b"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                n.check_env(bad)


class Window(unittest.TestCase):
    """반납 알림은 현지 달력으로 "기한 전날"에 넣는다. 어제 못 넣었으면 오늘 따라잡되, 이미 지난 기한은 넣지 않는다."""

    def picks(self, now, due):
        start, end = n.reminder_window(now, SEOUL)
        return start < due < end

    def test_due_tomorrow_local(self):
        self.assertEqual(n.due_at(NOW), NOW + timedelta(days=14))
        now = kst(2026, 12, 2, 9)
        self.assertEqual(n.reminder_window(now, SEOUL), (now, kst(2026, 12, 4)))
        self.assertTrue(self.picks(now, kst(2026, 12, 3, 0, 30)))   # 내일 00:30(UTC 로는 오늘) 기한도 "내일"
        self.assertTrue(self.picks(now, kst(2026, 12, 3, 23, 59)))
        self.assertFalse(self.picks(now, kst(2026, 12, 4, 0, 0)))    # 모레는 아직

    def test_catch_up_missed_day_but_not_past_due(self):
        now = kst(2026, 12, 3, 9)                                    # 어제(12-02) 스케줄러가 돌지 않았다
        self.assertTrue(self.picks(now, kst(2026, 12, 3, 18)))       # 오늘 18시 기한: 아직 안 지났으니 지금 넣는다
        self.assertFalse(self.picks(now, kst(2026, 12, 3, 8)))       # 오늘 08시 기한: 이미 지났다(연체 알림은 다른 일)

    def test_still_due_at_send_time(self):
        due, now = kst(2026, 12, 3, 18), kst(2026, 12, 3, 9)
        payload = {"template": "due_reminder", "due_date": "2026-12-03"}
        self.assertTrue(n.reminder_still_due(due, False, payload, now, SEOUL))
        self.assertFalse(n.reminder_still_due(due, True, payload, now, SEOUL))                      # 반납함
        self.assertFalse(n.reminder_still_due(due, False, payload, kst(2026, 12, 3, 19), SEOUL))    # 기한 지남
        self.assertFalse(n.reminder_still_due(kst(2026, 12, 10, 18), False, payload, now, SEOUL))  # 기한 날짜가 바뀜


class Render(unittest.TestCase):
    def test_reminder_uses_local_dates(self):
        due = kst(2026, 12, 3, 0, 30)
        mail = render(due=due, now=kst(2026, 12, 2, 9))
        self.assertEqual((mail.to, mail.message_id, mail.headers["X-Library-Job"]), ("a@example.com", n.message_id("k"), "k"))
        self.assertIn("2026-12-03", mail.body)                       # UTC 날짜(12-02)가 아니라 한국 날짜
        self.assertIn("내일", mail.subject)
        self.assertIn("오늘", render(due=kst(2026, 12, 3, 18), now=kst(2026, 12, 3, 9)).subject)   # 따라잡은 알림
        notice = render(payload={"template": "due_reminder", "manual": True}, due=due, now=kst(2026, 11, 20, 9))
        self.assertNotIn("내일", notice.subject)
        self.assertIn("2026-12-03", notice.body)

    def test_bad_payload_is_invalid(self):
        for kind, payload, email in (("unknown", {}, "a@example.com"),
                                     ("due_reminder", {"template": "rental_confirmation"}, "a@example.com"),
                                     ("due_reminder", {}, "not-an-address"),
                                     ("due_reminder", {}, "a@example.com\r\nBcc: x@example.com")):
            with self.subTest(kind=kind, payload=payload, email=email), self.assertRaises(n.InvalidPayload):
                render(kind, payload, email)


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
