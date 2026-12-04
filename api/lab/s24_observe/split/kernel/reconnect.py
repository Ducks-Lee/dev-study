"""24단계: 브로커에 다시 붙을 때 기다리는 시간(도메인. 시계와 브로커를 모른다).

22단계까지 소비자는 연결이나 큐 선언이 실패하면 0.5초 뒤 다시 했다(mode="fixed"). 같은 이름의 큐가 다른 설정으로 이미 있으면
선언은 영영 실패하므로 0.5초마다 끝없이 다시 붙는다(로그 경고만 남고 멈추지 않는다). 24단계 기본(mode="backoff")은
실패가 이어질수록 두 배씩 늘려 기다리고(상한 cap) 실제로 일을 하면(아래 HEALTHY_AFTER 설명) 처음으로 되돌린다.
기다리는 시간을 늘려도 고장은 그대로다. 그래서 다시 붙은 횟수를 지표로 내고 경보를 건다(observe/metrics.py, 실험 6).

횟수 상한(max_failures, 기본 20): 실패가 이어져 20번째가 되면 기다리지 않고 GaveUp 을 던진다. 쓰는 쪽은 멈추고 사람을 부른다
(소비자 프로세스는 종료 코드 3 으로 끝나고, 대여 서비스 안의 중계는 스레드만 멈추고 amqp_gave_up 지표를 1 로 둔다).
포기하기까지 다시 붙기 전에 기다린 시간만 합치면(연결 시도·선언·정리 시간은 빼고) 흩뿌리기 없을 때 최대 0.5+1+2+4+8+16 + 30*13 = 421.5초(약 7분), 흩뿌리기(full)면 평균 그 절반쯤이다.
브로커를 다시 띄우는 몇 분 정도는 견디고, 그보다 긴 고장은 사람이 봐야 한다고 봤다. 고정 방식(fixed)은 22단계 비교용이라 상한이 없다.
"""

from dataclasses import dataclass, field

from .retry import Backoff

DEFAULT_MAX_FAILURES = 20
# 실패 수를 처음으로 되돌리는 때: 연결과 선언이 된 것만으로는 되돌리지 않는다(연결은 되는데 발행이나 구독이 매번 실패하면 상한에
# 닿지 않으므로. 2회차 교차검토 반례). 실제로 일을 한 때(중계는 발행 확인을 받은 때, 소비자는 메시지 하나를 처리한 때)나,
# 할 일이 없어도 오류 없이 이만큼 붙어 있었던 때 되돌린다. 시계는 쓰는 쪽이 잰다
HEALTHY_AFTER = 30.0
EXIT_GAVE_UP = 3            # 소비자 프로세스가 포기하고 끝날 때의 종료 코드(Docker 재시작 정책과 상태 기록에 드러나게)


class GaveUp(Exception):
    """다시 붙기 실패가 상한에 닿았다. 더 기다리지 말고 멈춰 사람을 부른다."""


@dataclass
class Reconnect:
    mode: str = "backoff"            # fixed(22단계와 같음) | backoff
    fixed_delay: float = 0.5
    backoff: Backoff = field(default_factory=lambda: Backoff(base=0.5, cap=30.0, jitter="full"))
    max_failures: int | None = DEFAULT_MAX_FAILURES     # None 이면 끝없이(고정 방식은 늘 None)
    failures: int = 0                # 마지막으로 정상 동작한 뒤 이어진 실패 수

    def __post_init__(self):
        if self.mode not in ("fixed", "backoff"):
            raise ValueError(f"mode 는 fixed 나 backoff: {self.mode}")
        if self.mode == "fixed":
            self.max_failures = None
        if self.max_failures is not None and self.max_failures < 1:
            raise ValueError("max_failures 는 1 이상이거나 None")

    @classmethod
    def from_setting(cls, mode: str, max_setting: str | None) -> "Reconnect":
        """환경 변수 값으로 만든다. max_setting 이 None 이면 기본 20, "off" 면 상한 없음."""
        if max_setting is None:
            limit = DEFAULT_MAX_FAILURES
        elif max_setting == "off":
            limit = None
        else:
            try:
                limit = int(max_setting)
            except ValueError:
                raise ValueError(f"다시 붙기 상한은 1 이상의 정수나 off: {max_setting}") from None
            if limit < 1:
                raise ValueError(f"다시 붙기 상한은 1 이상의 정수나 off: {max_setting}")
        return cls(mode=mode, max_failures=limit)

    def max_total_wait(self) -> float | None:
        """포기하기 전까지 기다리는 시간 합의 최댓값(흩뿌리기 없는 간격으로 셈). 상한이 없으면 None."""
        if self.max_failures is None:
            return None
        b = self.backoff
        return sum(min(b.cap, b.base * (2.0 ** min(n - 1, 60))) for n in range(1, self.max_failures))

    def failed(self) -> float:
        """실패를 하나 세고, 다시 붙기 전에 기다릴 초를 돌려준다. 상한에 닿으면 GaveUp."""
        self.failures += 1
        if self.max_failures is not None and self.failures >= self.max_failures:
            raise GaveUp(f"다시 붙기 {self.failures}번 연속 실패")
        if self.mode == "fixed":
            return self.fixed_delay
        return self.backoff.delay(self.failures)

    def healthy(self) -> None:
        """실제로 일을 했다(발행 확인을 받았거나 메시지를 처리했다), 또는 오류 없이 HEALTHY_AFTER 초 붙어 있었다."""
        self.failures = 0
