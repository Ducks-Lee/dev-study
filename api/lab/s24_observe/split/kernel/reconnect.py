"""24단계: 브로커에 다시 붙을 때 기다리는 시간(도메인. 시계와 브로커를 모른다).

22단계까지 소비자는 연결이나 큐 선언이 실패하면 0.5초 뒤 다시 했다(mode="fixed"). 같은 이름의 큐가 다른 설정으로 이미 있으면
선언은 영영 실패하므로 0.5초마다 끝없이 다시 붙는다(로그 경고만 남고 멈추지 않는다). 24단계 기본(mode="backoff")은
실패가 이어질수록 두 배씩 늘려 기다리고(상한 cap) 한 번 붙어서 메시지를 받기 시작하면 처음으로 되돌린다.
기다리는 시간을 늘려도 고장은 그대로다. 그래서 다시 붙은 횟수를 지표로 내고 경보를 건다(observe/metrics.py, 실험 6).
"""

from dataclasses import dataclass, field

from .retry import Backoff


@dataclass
class Reconnect:
    mode: str = "backoff"            # fixed(22단계와 같음) | backoff
    fixed_delay: float = 0.5
    backoff: Backoff = field(default_factory=lambda: Backoff(base=0.5, cap=30.0, jitter="full"))
    failures: int = 0                # 마지막으로 정상 동작한 뒤 이어진 실패 수

    def __post_init__(self):
        if self.mode not in ("fixed", "backoff"):
            raise ValueError(f"mode 는 fixed 나 backoff: {self.mode}")

    def failed(self) -> float:
        """실패를 하나 세고, 다시 붙기 전에 기다릴 초를 돌려준다."""
        self.failures += 1
        if self.mode == "fixed":
            return self.fixed_delay
        return self.backoff.delay(self.failures)

    def healthy(self) -> None:
        """붙어서 일을 시작했다(메시지를 받았거나 선언이 끝났다)."""
        self.failures = 0
