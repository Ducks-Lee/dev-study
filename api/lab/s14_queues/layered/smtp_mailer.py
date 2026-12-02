"""14단계: 메일 보내기 약속(ports.Mailer)을 SMTP 로 구현한다. 인프라 계층에 속한다.

이 실습은 실제 메일을 보내지 않는다. 받는 서버 주소가 이 컴퓨터(127.0.0.1, ::1, localhost)가 아니면 만들 때 멈춘다.
이 컴퓨터에 띄운 가짜 SMTP 서버(fake_smtp_server.py)로만 보낸다.

실패 나누기
- 연결 실패, 시간 초과, 연결 끊김, SMTP 4xx: MailTemporaryError(다시 보내 볼 만하다)
  DATA 를 보낸 뒤 시간 초과나 끊김이면 메일 서버가 이미 받았을 수도 있다. 다시 보내면 두 번 갈 수 있다.
  그래서 메일마다 같은 Message-ID 를 붙여, 받는 쪽이 거를 수 있게 한다(거르는지는 받는 쪽에 달렸다)
- SMTP 5xx(받는 사람 없음 등): MailPermanentError(다시 보내도 같다)
"""

import smtplib
import socket
from email.message import EmailMessage

from .notifications import Email
from .ports import MailPermanentError, MailTemporaryError

LOCAL_HOSTS = ("127.0.0.1", "::1", "localhost")
SENDER = "library@library.invalid"


class SmtpMailer:
    def __init__(self, host: str = "127.0.0.1", port: int = 8279, timeout: float = 5.0):
        if host not in LOCAL_HOSTS:
            raise RuntimeError("BOOKS_SMTP_HOST 는 이 컴퓨터(127.0.0.1, ::1, localhost)만 받는다. 이 실습은 실제 메일을 보내지 않는다")
        if not 1 <= port <= 65535 or timeout <= 0:
            raise RuntimeError("BOOKS_SMTP_PORT 는 1–65535, BOOKS_SMTP_TIMEOUT 은 0보다 커야 한다")
        self.host, self.port, self.timeout = host, port, timeout

    def send(self, email: Email) -> None:
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = SENDER, email.to, email.subject
        msg["Message-ID"] = email.message_id
        for name, value in email.headers.items():
            msg[name] = value
        msg.set_content(email.body)
        try:
            with smtplib.SMTP(self.host, self.port, timeout=self.timeout) as smtp:
                smtp.send_message(msg)
        except smtplib.SMTPRecipientsRefused as e:
            codes = [code for code, _ in e.recipients.values()]
            raise (MailTemporaryError if all(400 <= c < 500 for c in codes) else MailPermanentError)("받는 사람을 거절했다") from e
        except smtplib.SMTPResponseException as e:
            if 400 <= e.smtp_code < 500:
                raise MailTemporaryError(f"메일 서버가 잠시 받지 않는다(SMTP {e.smtp_code})") from e
            raise MailPermanentError(f"메일 서버가 거절했다(SMTP {e.smtp_code})") from e
        except (OSError, socket.timeout, smtplib.SMTPException) as e:
            # 연결 실패, 시간 초과, 연결 끊김. 어디서 끊겼는지에 따라 메일 서버가 받았을 수도 있다
            raise MailTemporaryError(f"메일 서버와 주고받지 못했다({type(e).__name__})") from e
