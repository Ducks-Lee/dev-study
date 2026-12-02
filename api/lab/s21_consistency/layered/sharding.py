"""19단계 Q26: 회원 번호로 DB 를 나누기(샤딩)의 규칙. 도메인 계층에 속한다(DB 를 모른다). 서버에는 붙이지 않았고,
shard_demo.py(실험 sharding)가 api-lab PostgreSQL 의 시험용 DB 두 개에 붙여 본다.

- 어느 샤드인가: 회원 번호 → 논리 칸(bucket) → 샤드. 칸은 처음부터 넉넉히(BUCKETS 개) 만들고, 칸 → 샤드 표만 바꿔 옮긴다
  (회원 번호 % 샤드 수 로 바로 정하면 샤드 수를 바꿀 때 대부분의 회원이 다른 샤드로 가야 한다: moved_fraction 으로 비교)
- 번호 만들기: 샤드마다 시퀀스를 따로 두면 두 샤드가 같은 번호를 낸다. 번호 안에 샤드 번호를 넣는다(global_id)
- 여러 샤드에 걸친 목록: 모든 샤드에 같은 커서 조건(정렬 키 > 커서)으로 limit+1 개씩 물어 합친 뒤 앞에서 limit 개(merge_page)
"""

import hashlib
import heapq
from dataclasses import dataclass

BUCKETS = 64          # 논리 칸 수. 샤드 수의 상한이기도 하다(칸 하나는 한 샤드에만)
SHARD_BITS = 6        # 번호 안에 샤드 번호를 넣는 자리(최대 64 샤드)
MAX_ID = 2 ** 63 - 1  # 번호를 담는 PostgreSQL bigint 의 상한. 그래서 일련번호는 2^57 - 1 까지(2회차 교차검토 15번)


def bucket_of(member_id: int) -> int:
    """회원 번호 → 칸. 번호가 차례로 늘어도 칸이 고르게 퍼지게 해시한다(번호 % 칸 수 면 최근 가입자가 몰리지는 않지만,
    번호를 특정 규칙으로 나눠 주는 경우 치우칠 수 있다)."""
    digest = hashlib.blake2b(member_id.to_bytes(8, "big", signed=True), digest_size=8).digest()
    return int.from_bytes(digest, "big") % BUCKETS


def even_map(shards: int) -> list[int]:
    """칸 → 샤드 표. 칸을 샤드에 고르게 나눈다(칸 i → i % shards)."""
    if not 1 <= shards <= BUCKETS:
        raise ValueError(f"샤드 수는 1–{BUCKETS}")
    return [i % shards for i in range(BUCKETS)]


def rebalance(old: list[int], shards: int) -> list[int]:
    """샤드를 늘릴 때 칸을 가장 적게 옮기는 새 표. 각 샤드가 가질 칸 수를 맞추되, 넘치는 샤드에서만 칸을 떼어 새 샤드에 준다."""
    if len(old) != BUCKETS or shards < max(old) + 1:
        raise ValueError("샤드를 줄이는 것은 이 함수가 다루지 않는다")
    if shards > BUCKETS:
        raise ValueError(f"샤드 수는 칸 수({BUCKETS})를 넘을 수 없다(칸 하나는 한 샤드에만)")
    want = [BUCKETS // shards + (1 if s < BUCKETS % shards else 0) for s in range(shards)]
    have: dict[int, list[int]] = {s: [] for s in range(shards)}
    for b, s in enumerate(old):
        have[s].append(b)
    new = list(old)
    spare = []
    for s in range(shards):
        while len(have[s]) > want[s]:
            spare.append(have[s].pop())
    for s in range(shards):
        while len(have[s]) < want[s]:
            b = spare.pop()
            have[s].append(b)
            new[b] = s
    return new


def shard_of(member_id: int, table: list[int]) -> int:
    return table[bucket_of(member_id)]


def moved_fraction(ids, before, after) -> float:
    """ids 중 샤드가 바뀌는 비율. before/after 는 번호 → 샤드 함수."""
    ids = list(ids)
    return sum(1 for i in ids if before(i) != after(i)) / len(ids)


def global_id(shard: int, local_seq: int) -> int:
    """샤드 번호를 아래 SHARD_BITS 비트에 넣은 번호. 두 샤드가 같은 local_seq 를 내도 번호가 겹치지 않고, 번호만 보고 샤드를 안다."""
    if not 0 <= shard < (1 << SHARD_BITS) or not 1 <= local_seq <= MAX_ID >> SHARD_BITS:
        raise ValueError("샤드 번호나 일련번호가 범위 밖(일련번호는 1–2^57-1: 번호가 bigint 에 들어가야 한다)")
    return (local_seq << SHARD_BITS) | shard


def shard_of_id(gid: int) -> int:
    return gid & ((1 << SHARD_BITS) - 1)


@dataclass(frozen=True)
class Row:
    key: tuple          # 정렬 키(예: (created_at, id)). 모든 샤드에서 겹치지 않아야 한다(id 가 global_id 라 겹치지 않는다)
    value: object


def merge_page(fetch, shards: int, limit: int, descending: bool = False) -> tuple[list[Row], tuple | None]:
    """샤드 shards 곳에서 정렬 키 순서로 받은 목록을 합쳐 앞에서 limit 개와 다음 커서(마지막 키)를 돌려준다.
    fetch(샤드 번호, n): 그 샤드에서 정렬 키 순서로 n 개까지 돌려준다(커서 조건은 부르는 쪽이 넣는다. 인프라가 SQL 의 LIMIT 으로 구현).
    이 함수가 샤드마다 limit+1 개를 묻는다(2회차 교차검토 14번). limit 개만 받으면, 한 샤드에 행이 더 있어도 합친 수가 limit 이라
    "다음 쪽 없음"으로 잘못 답한다. limit+1 개면 충분하다: 전체 앞 limit 개는 어느 샤드에서 오든 그 샤드의 앞 limit 개 안에 있고,
    합친 수가 limit 을 넘는지로 다음 쪽이 있는지 안다.
    다음 쪽은 모든 샤드에 "키 > 커서"(내림차순이면 <)로 다시 묻는다. 쪽 번호(OFFSET)는 샤드마다 offset+limit 개를 받아야 해 쓰지 않는다.
    데이터가 그대로일 때의 약속이다. 옮기거나 넣는 중에도 같은 결과가 필요하면 커서에 조회 시점과 샤드 배치 판이 더 필요하다."""
    if limit < 1:
        raise ValueError("limit 은 1 이상")
    per_shard = []
    for i in range(shards):
        rows = list(fetch(i, limit + 1))
        if len(rows) > limit + 1:
            raise ValueError(f"샤드 {i}가 요청한 {limit + 1}개보다 많이 돌려줬다")
        keys = [r.key for r in rows]
        if keys != sorted(keys, reverse=descending):
            raise ValueError("샤드가 준 목록이 정렬 키 순서가 아니다")
        per_shard.append(rows)
    merged = list(heapq.merge(*per_shard, key=lambda r: r.key, reverse=descending))
    page = merged[:limit]
    more = len(merged) > limit
    return page, (page[-1].key if more and page else None)
