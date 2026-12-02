"""연체료 하나에 결제 하나(10단계 교차검토에서 더함).

멱등 키((회원, 키) 기본 키)는 "같은 요청을 다시 보낸 것"만 막는다. 다음 경우는 키가 다르거나 없어서 막지 못한다.
- 클라이언트가 응답을 못 받았다고 보고 새 키로 다시 보냄
- 보관 기간이 지나 키를 지운 뒤 같은 키로 다시 보냄
- 회원과 관리자가 같은 대여 기록의 연체료를 각자 결제함(키는 회원마다 따로 센다)

"대여 기록 하나에 failed 가 아닌 결제는 하나"는 업무 규칙이라서 키와 따로 DB 제약으로 둔다(부분 고유 인덱스).
failed(결제 서비스가 거절, 돈이 나가지 않음)는 빼서, 거절된 뒤에는 새로 결제할 수 있게 한다.
같은 대여 기록으로 동시에 두 결제를 넣으면 뒤 요청의 INSERT 가 앞 요청의 커밋을 기다렸다가 고유 위반이 된다.

Revision ID: 0008
Revises: 0007
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 이미 같은 대여 기록에 failed 가 아닌 결제가 둘 이상 있으면 인덱스를 만들 수 없다. 어느 결제를 남길지는
    # 결제 서비스 기록을 보고 사람이 정할 일이라 자동으로 지우지 않고, 읽기 쉬운 오류로 멈춘다.
    dup = op.get_bind().exec_driver_sql(
        "SELECT rental_id, count(*) AS n FROM payments WHERE status <> 'failed' "
        "GROUP BY rental_id HAVING count(*) > 1 ORDER BY rental_id LIMIT 20").fetchall()
    if dup:
        listed = ", ".join(f"대여 {r[0]}: 결제 {r[1]}개" for r in dup)
        raise RuntimeError("같은 대여 기록에 failed 가 아닌 결제가 둘 이상 있어 0008 을 적용할 수 없다"
                           f"({listed}). 실습 DB라면 결제 표를 비운 뒤 다시 실행한다(api/README.md 10단계 행). "
                           "실제 DB라면 결제 서비스 기록과 대조해 남길 결제를 정한 뒤 다시 실행한다")
    op.execute("CREATE UNIQUE INDEX payments_one_open_per_rental ON payments (rental_id) WHERE status <> 'failed'")


def downgrade() -> None:
    op.execute("DROP INDEX payments_one_open_per_rental")
