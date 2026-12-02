"""14단계: 이 컴퓨터에서만 받는 가짜 SMTP 서버(aiosmtpd). 실제로 메일을 보내지 않는다. 시험과 실험이 쓴다.

받은 메일을 기억하고(--log 를 주면 한 통에 한 줄씩 JSON 으로 적는다), 실험에 필요한 상황을 흉내 낸다.
- --delay 초:      DATA 를 받은 뒤 이만큼 기다렸다가 250 으로 답한다(느린 메일 서버)
- --fail-first N:  처음 N 통은 451(잠시 받지 않음)로 답한다
- --reject 주소:   이 받는 사람은 550(받는 사람 없음)
- 늦게 답하는 동안 보내는 쪽이 연결을 끊으면(프로세스가 죽으면) 그 메일은 받지 않은 것으로 친다
- --dedupe:        같은 (받는 사람, Message-ID) 를 두 번째로 받으면 250 으로 답하되 기록하지 않는다(받는 쪽이 Message-ID 로 중복을 거르는 경우).
                   Message-ID 는 (환경 이름, 작업 열쇠)로 만들므로 DB 가 다르면 열쇠가 같아도 거르지 않는다.
                   실제 메일 서버가 이렇게 하는지는 서버마다 다르다(이 예제가 확인한 것은 없다)

실행: python fake_smtp_server.py --port 8280 [--delay 0.5] [--log mail.jsonl]
"""

import argparse
import asyncio
import json
import threading
import signal
import time
from dataclasses import dataclass, field
from email import message_from_bytes
from email.policy import default as default_policy

from aiosmtpd.controller import Controller


@dataclass
class Received:
    at: float
    message_id: str
    to: list[str]
    subject: str
    job: str | None
    duplicate: bool


@dataclass
class MailBox:
    delay: float = 0.0
    fail_first: int = 0
    reject: set[str] = field(default_factory=set)
    dedupe: bool = False
    log_path: str | None = None
    messages: list[Received] = field(default_factory=list)
    dropped: int = 0  # dedupe 로 거른 수
    aborted: int = 0  # 250 으로 답하기 전에 보내는 쪽이 끊어 받지 않은 수
    lock: threading.Lock = field(default_factory=threading.Lock)

    def ids(self) -> list[str]:
        with self.lock:
            return [m.message_id for m in self.messages]

    def count(self) -> int:
        with self.lock:
            return len(self.messages)

    def clear(self) -> None:
        with self.lock:
            self.messages.clear()
            self.dropped = self.aborted = 0


class Handler:
    def __init__(self, box: MailBox):
        self.box = box

    async def handle_RCPT(self, server, session, envelope, address, rcpt_options):
        if address in self.box.reject:
            return "550 5.1.1 받는 사람이 없습니다(가짜)"
        envelope.rcpt_tos.append(address)
        return "250 OK"

    async def handle_DATA(self, server, session, envelope):
        with self.box.lock:
            if self.box.fail_first > 0:
                self.box.fail_first -= 1
                return "451 4.3.0 잠시 받을 수 없습니다(가짜)"
        if self.box.delay:
            await asyncio.sleep(self.box.delay)
        msg = message_from_bytes(envelope.content, policy=default_policy)
        mid, job = str(msg.get("Message-ID", "")), msg.get("X-Library-Job")
        with self.box.lock:
            if server.transport is None or server.transport.is_closing():
                # 250 으로 답하기 전에 보내는 쪽이 끊었다(보내는 프로세스가 죽음). 실제 메일 서버처럼 받지 않은 것으로 친다
                self.box.aborted += 1
                self._log("aborted", mid, envelope, msg, job, False)
                return "421 연결이 끊겼습니다"
            # 중복은 (받는 사람, Message-ID) 가 같을 때다. Message-ID 에는 환경(DB) 이름이 섞여 있어 환경이 다르면 다른 메일로 본다
            dup = any(m.message_id == mid and m.to == list(envelope.rcpt_tos) for m in self.box.messages)
            if dup and self.box.dedupe:
                self.box.dropped += 1
                self._log("dropped", mid, envelope, msg, job, True)
                return "250 OK (이미 받은 Message-ID)"
            rec = Received(time.time(), mid, list(envelope.rcpt_tos), str(msg.get("Subject", "")), job, dup)
            self.box.messages.append(rec)
            self._log("accepted", mid, envelope, msg, job, dup, rec.at)
        return "250 OK"

    def _log(self, outcome, mid, envelope, msg, job, dup, at=None) -> None:
        """한 통에 한 줄(JSON). outcome: accepted(받음), dropped(같은 Message-ID 라 거름), aborted(답하기 전에 끊김)."""
        if self.box.log_path:
            line = {"outcome": outcome, "at": at or time.time(), "message_id": mid, "to": list(envelope.rcpt_tos),
                    "subject": str(msg.get("Subject", "")), "job": job, "duplicate": dup}
            with open(self.box.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(line, ensure_ascii=False) + "\n")


def start(port: int, box: MailBox | None = None) -> tuple[Controller, MailBox]:
    """같은 프로세스에서 띄운다(시험용). 끝나면 controller.stop()."""
    box = box or MailBox()
    controller = Controller(Handler(box), hostname="127.0.0.1", port=port, ready_timeout=10)
    controller.start()
    return controller, box


def read_log(path: str, outcome: str | None = "accepted") -> list[dict]:
    """로그 파일의 줄들. outcome 을 주면 그 결과만(기본: 받은 메일만), None 이면 모두."""
    try:
        with open(path, encoding="utf-8") as f:
            lines = [json.loads(line) for line in f if line.strip()]
    except FileNotFoundError:
        return []
    return [x for x in lines if outcome is None or x.get("outcome") == outcome]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8280)
    parser.add_argument("--delay", type=float, default=0.0)
    parser.add_argument("--fail-first", type=int, default=0)
    parser.add_argument("--reject", action="append", default=[])
    parser.add_argument("--dedupe", action="store_true")
    parser.add_argument("--log")
    args = parser.parse_args()
    box = MailBox(args.delay, args.fail_first, set(args.reject), args.dedupe, args.log)
    controller, _ = start(args.port, box)
    print(f"가짜 SMTP 서버: 127.0.0.1:{args.port} (지연 {args.delay}초)", flush=True)

    def on_term(*_):
        # 15단계: 컨테이너의 첫 프로세스(PID 1)는 처리기를 두지 않은 SIGTERM 을 무시한다. 그러면 docker stop 이 기다리다 SIGKILL 로
        # 끝낸다(기본 10초). Ctrl+C 와 같이 끝나게 한다
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, on_term)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        controller.stop()


if __name__ == "__main__":
    main()
