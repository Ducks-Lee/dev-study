"""포인트 서비스의 도메인 규칙. 다른 계층을 불러오지 않는다.

- 적립: 대여 한 건에 한 번. 포인트 = 대여료 × 10% (원 아래 버림). 같은 대여를 다시 적립하라고 하면 지난 결과(replayed)
- 회수: 대여 한 건에 한 번. 적립한 만큼 빼는 줄(음수)을 남긴다. 적립 전이면 0 포인트 회수 줄을 남긴다(회수 표시)
- 회수 표시가 있으면 그 대여의 적립은 거절한다(refused). 취소 사가의 회수가 확정 사가의 적립보다 먼저 도착하는 경우를 막는다.
  두 사가는 따로 돌기 때문에(포인트 서비스가 잠시 죽었다 살아나면) 도착 순서가 뒤집힐 수 있다
- 잔액은 줄의 합이다. 회원이 적립 포인트를 이미 썼으면 잔액이 음수가 될 수 있다(이 실습은 포인트 쓰기를 만들지 않았다)
"""

RATE_PERCENT = 10
AWARD, REVOKE = "award", "revoke"
AWARDED, REPLAYED, REFUSED, REVOKED = "awarded", "replayed", "refused", "revoked"
MEMBER_MISMATCH = "member-mismatch"      # 적립한 회원과 회수 요청의 회원이 다르다(부르는 쪽의 잘못). 아무것도 적지 않는다


class PointsError(Exception):
    pass


class InvalidAmount(PointsError):
    pass


def points_for(amount: int) -> int:
    if amount < 0 or amount > 1_000_000:
        raise InvalidAmount(f"대여료가 범위를 벗어났다: {amount}")
    return amount * RATE_PERCENT // 100


def judge_award(has_award: bool, has_revoke: bool) -> str:
    """적립 요청: "insert"(새로 적립), REPLAYED, REFUSED."""
    if has_revoke:
        return REFUSED
    return REPLAYED if has_award else "insert"


def judge_revoke(award_points: int | None, has_revoke: bool, award_member: int | None = None,
                 member: int | None = None) -> tuple[str, int]:
    """회수 요청: (결과, 남길 포인트). 적립이 없으면 0 포인트 회수 표시. 적립한 회원과 요청의 회원이 다르면 MEMBER_MISMATCH."""
    if award_member is not None and member is not None and award_member != member:
        return MEMBER_MISMATCH, 0
    if has_revoke:
        return REPLAYED, 0
    return "insert", -(award_points or 0)
