"""회원 모듈 내부: 회원 규칙. 다른 모듈은 이 파일을 직접 쓰지 않고 members.api를 쓴다."""

from dataclasses import dataclass

POINT_PERCENT = 1


@dataclass
class Member:
    name: str
    regular: bool = False
    points: int = 0


def points_for(amount: int) -> int:
    """결제 금액의 1%를 적립한다. 원 단위 아래는 버린다."""
    return amount * POINT_PERCENT // 100
