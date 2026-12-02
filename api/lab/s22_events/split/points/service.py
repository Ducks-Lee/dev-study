"""포인트 서비스의 응용 계층. 저장소가 대여 번호마다 잠그고(한 대여의 적립과 회수가 동시에 와도 순서를 하나로) 규칙을 적용한다."""

from typing import Protocol

from . import domain


class LedgerRepo(Protocol):
    def award(self, rental_id: int, member_id: int, points: int) -> str:
        """대여 번호로 잠그고 domain.judge_award 대로 적립한다."""

    def revoke(self, rental_id: int, member_id: int) -> str:
        """대여 번호로 잠그고 domain.judge_revoke 대로 회수한다."""

    def balance(self, member_id: int) -> int: ...


class PointsService:
    def __init__(self, repo: LedgerRepo):
        self.repo = repo
        self.stats = {"awarded": 0, "replayed": 0, "refused": 0, "revoked": 0}

    def award(self, rental_id: int, member_id: int, amount: int) -> str:
        result = self.repo.award(rental_id, member_id, domain.points_for(amount))
        self.stats[result] = self.stats.get(result, 0) + 1
        return result

    def revoke(self, rental_id: int, member_id: int) -> str:
        result = self.repo.revoke(rental_id, member_id)
        self.stats[result] = self.stats.get(result, 0) + 1
        return result

    def balance(self, member_id: int) -> int:
        return self.repo.balance(member_id)
