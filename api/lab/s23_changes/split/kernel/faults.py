"""실험용 장애 주입(21단계). 환경 변수 BOOKS_CRASH="지점:확률,지점:확률" 로 켠다. 꺼져 있으면 아무 일도 하지 않는다.

지점에 닿을 때마다 그 확률로 프로세스를 바로 끝낸다(os._exit). 정리 코드(finally, atexit)도 돌지 않는다.
전원이 나가거나 컨테이너가 강제로 죽는 경우를 흉내 낸다. 컨테이너의 restart 정책이 다시 띄운다.

    after-commit         대여를 커밋한 뒤, 이벤트를 보내기 전(이중 쓰기에서 메시지를 잃는 지점)
    relay-after-publish  아웃박스 릴레이가 브로커에 보낸 뒤, 보냈다고 적기 전(같은 메시지가 두 번 가는 지점)
    saga-before-advance  사가가 다른 서비스를 부른 뒤, 결과를 적기 전
"""

import logging
import os
import random

log = logging.getLogger("faults")


def parse(setting: str | None) -> dict[str, float]:
    out = {}
    for part in (setting or "").split(","):
        if part.strip():
            point, _, prob = part.partition(":")
            out[point.strip()] = float(prob or "1")
    return out


class Faults:
    def __init__(self, setting: str | None = None, rng: random.Random | None = None, exit_=os._exit):
        self.points = parse(setting)
        self.rng = rng or random.Random()
        self.exit = exit_

    @classmethod
    def from_env(cls) -> "Faults":
        return cls(os.environ.get("BOOKS_CRASH"))

    def __call__(self, point: str) -> None:
        prob = self.points.get(point)
        if prob and self.rng.random() < prob:
            log.error("장애 주입: %s 에서 프로세스를 끝낸다", point)
            logging.shutdown()
            self.exit(70)
