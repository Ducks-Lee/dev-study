"""14단계 인프라 시험: SMTP 메일 보내기(smtp_mailer.py)를 이 컴퓨터의 가짜 SMTP 서버(fake_smtp_server.py)로 확인한다.

- 보낸 메일이 Message-ID, 제목, 작업 열쇠 헤더를 그대로 갖고 도착한다
- 451 은 일시 실패, 550 은 영구 실패, 응답이 늦으면 시간 초과(일시 실패), 서버가 없으면 일시 실패
- 이 컴퓨터가 아닌 주소는 만들 때 거절한다(실제 메일을 보내지 않는다)

실행 (s14_queues 폴더에서): python -m unittest test_smtp_mailer -v
"""

import socket
import unittest

import fake_smtp_server
from layered.notifications import Email, message_id
from layered.ports import MailPermanentError, MailTemporaryError
from layered.smtp_mailer import SmtpMailer


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def mail(to="a@example.com", key="k1") -> Email:
    return Email(to, "제목", "본문", message_id(key), {"X-Library-Job": key})


class Smtp(unittest.TestCase):
    def setUp(self):
        self.port = free_port()
        self.controller, self.box = fake_smtp_server.start(self.port)
        self.mailer = SmtpMailer("127.0.0.1", self.port, timeout=2)

    def tearDown(self):
        self.controller.stop()

    def test_delivered_with_headers(self):
        self.mailer.send(mail())
        [got] = self.box.messages
        self.assertEqual((got.message_id, got.to, got.subject, got.job), (message_id("k1"), ["a@example.com"], "제목", "k1"))

    def test_451_is_temporary_then_ok(self):
        self.box.fail_first = 1
        with self.assertRaises(MailTemporaryError):
            self.mailer.send(mail())
        self.mailer.send(mail())
        self.assertEqual(self.box.count(), 1)

    def test_550_is_permanent(self):
        self.box.reject = {"nobody@example.com"}
        with self.assertRaises(MailPermanentError):
            self.mailer.send(mail("nobody@example.com"))

    def test_timeout_is_temporary(self):
        self.box.delay = 1.5
        with self.assertRaises(MailTemporaryError):
            SmtpMailer("127.0.0.1", self.port, timeout=0.3).send(mail())

    def test_dedupe_by_message_id(self):
        self.box.dedupe = True
        self.mailer.send(mail())
        self.mailer.send(mail())
        self.assertEqual((self.box.count(), self.box.dropped), (1, 1))

    def test_no_server_is_temporary(self):
        with self.assertRaises(MailTemporaryError):
            SmtpMailer("127.0.0.1", free_port(), timeout=1).send(mail())

    def test_refuses_remote_host(self):
        with self.assertRaises(RuntimeError):
            SmtpMailer("smtp.example.com", 25)


if __name__ == "__main__":
    unittest.main()
