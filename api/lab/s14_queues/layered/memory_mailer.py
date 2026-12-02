"""14단계: 메일 보내기 약속(ports.Mailer)의 시험용 가짜 구현. 인프라 계층에 속한다. 네트워크를 쓰지 않는다.

받은 메일을 self.sent 에 모은다. 시험이 실패를 흉내 낼 수 있다.
- temporary_failures: 처음 몇 번은 MailTemporaryError(메일 서버가 잠시 받지 않는 상황)
- permanent_to: 이 주소로 보내면 MailPermanentError(받는 사람 없음, SMTP 550)
- dedupe: True 면 같은 Message-ID 의 두 번째 메일은 받지 않은 것으로 친다(받는 쪽이 Message-ID 로 중복을 거르는 경우)
"""

import threading
import time

from .notifications import Email
from .ports import MailPermanentError, MailTemporaryError


class MemoryMailer:
    def __init__(self, delay: float = 0.0, temporary_failures: int = 0, permanent_to: set[str] | None = None,
                 dedupe: bool = False):
        self.delay, self.temporary_failures = delay, temporary_failures
        self.permanent_to = permanent_to or set()
        self.dedupe = dedupe
        self.sent: list[Email] = []
        self.calls = 0
        self.lock = threading.Lock()

    def send(self, email: Email) -> None:
        with self.lock:
            self.calls += 1
            if self.temporary_failures > 0:
                self.temporary_failures -= 1
                raise MailTemporaryError("메일 서버가 잠시 받지 않는다(가짜, 451)")
        if email.to in self.permanent_to:
            raise MailPermanentError("받는 사람이 없다(가짜, 550)")
        if self.delay:
            time.sleep(self.delay)
        with self.lock:
            # 받는 쪽 중복 거르기: (받는 사람, Message-ID) 가 같으면 한 통으로 본다(fake_smtp_server 와 같은 범위)
            if self.dedupe and any(e.message_id == email.message_id and e.to == email.to for e in self.sent):
                return
            self.sent.append(email)

    def count(self, message_id: str) -> int:
        with self.lock:
            return sum(1 for e in self.sent if e.message_id == message_id)
