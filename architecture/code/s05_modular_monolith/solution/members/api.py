"""회원 모듈의 공개 창구. 다른 모듈은 이 파일에 있는 이름만 쓴다.

회원 객체(Member)는 밖으로 내보내지 않는다. 밖에는 bool, int 같은 단순한 값만 돌려준다.
그래야 회원 모듈 안을 바꿔도 다른 모듈이 깨지지 않는다.
"""

from members.domain import Member, points_for


class MembersApi:
    def __init__(self, regulars: frozenset[str] = frozenset()) -> None:
        self._members: dict[str, Member] = {name: Member(name, regular=True) for name in regulars}
        self._earned: dict[int, tuple[str, int]] = {}  # 주문 번호 -> (회원 이름, 적립한 포인트)

    def _member(self, name: str) -> Member:
        return self._members.setdefault(name, Member(name))

    def is_regular(self, name: str) -> bool:
        return self._member(name).regular

    def earn_points(self, name: str, order_id: int, amount: int) -> int:
        points = points_for(amount)
        self._member(name).points += points
        self._earned[order_id] = (name, points)
        return points

    def revoke_points(self, order_id: int) -> int:
        """주문 하나로 적립한 포인트를 되돌린다. 적립한 적이 없으면 0."""
        name, points = self._earned.pop(order_id, (None, 0))
        if name is not None:
            self._member(name).points -= points
        return points

    def points_of(self, name: str) -> int:
        return self._member(name).points
