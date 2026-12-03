"""23단계: 기능 플래그를 일부 사용자에게만 켜는 규칙. 도메인 계층(계산만. 파일도 시계도 모른다).

규칙(Rule)
- enabled: 플래그 자체를 끄면 아무에게도 켜지 않는다(끄기 스위치가 가장 먼저)
- deny:    이 회원에게는 늘 끔(예: 문제를 알린 회원)
- members: 이 회원에게는 늘 켬(예: 직원, 먼저 써 볼 회원)
- percent: 나머지 회원 가운데 이 비율(0–100, 소수 둘째 자리까지)에게 켬

같은 회원은 늘 같은 결과를 받아야 한다(요청마다 무작위면 화면이 켜졌다 꺼졌다 한다). 그래서 무작위 대신
sha256("플래그 이름:회원 번호")의 앞 8바이트를 10000 으로 나눈 나머지(0–9999, "칸")로 나눈다.
- 서버가 여럿이어도, 다시 켜도 같은 칸이다(프로세스마다 다른 Python 의 hash() 는 쓰지 않는다)
- 비율을 10% 에서 25% 로 올리면 칸 0–999 에 더해 1000–2499 가 켜진다. 이미 켜진 회원이 꺼지지 않는다
- 플래그 이름을 칸 계산에 넣는다. 넣지 않으면 모든 플래그의 10% 가 같은 회원이 된다
"""

import hashlib
from decimal import Decimal
from dataclasses import dataclass, field

BUCKETS = 10000


@dataclass(frozen=True)
class Rule:
    enabled: bool = True
    percent: float = 0.0
    members: frozenset[int] = field(default_factory=frozenset)
    deny: frozenset[int] = field(default_factory=frozenset)


def bucket(flag: str, member_id: int) -> int:
    digest = hashlib.sha256(f"{flag}:{member_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big") % BUCKETS


def decide(flag: str, rule: Rule, member_id: int | None) -> bool:
    """로그인하지 않은 요청(member_id None)은 비율로 나누지 않는다. 명단에도 없으므로 끔(같은 사람을 알아볼 수 없다)."""
    if not rule.enabled or member_id is None:
        return False
    if member_id in rule.deny:
        return False
    if member_id in rule.members:
        return True
    return bucket(flag, member_id) < round(rule.percent * BUCKETS / 100)


def parse_rule(raw) -> Rule:
    """스위치 파일의 값 하나를 규칙으로. true/false 는 16단계 모양(모두 켬/모두 끔) 그대로 받는다.
    틀린 모양은 ValueError(파일 전체를 틀린 것으로 본다. flags.py 가 마지막 정상 값을 쓴다)."""
    if isinstance(raw, bool):
        return Rule(enabled=raw, percent=100.0 if raw else 0.0)
    if not isinstance(raw, dict):
        raise ValueError("true/false 나 객체가 아니다")
    unknown = set(raw) - {"enabled", "percent", "members", "deny"}
    if unknown:
        raise ValueError(f"모르는 키: {sorted(unknown)}")
    enabled = raw.get("enabled", True)
    percent = raw.get("percent", 0)
    if not isinstance(enabled, bool):
        raise ValueError("enabled 는 true/false")
    if isinstance(percent, bool) or not isinstance(percent, (int, float)) or not 0 <= percent <= 100:
        raise ValueError("percent 는 0–100 의 수")
    if (Decimal(str(percent)) * 100) % 1 != 0:      # 2회차 교차검토 10: 허용 오차로 보면 1.000000001 이 통과했다
        # 교차검토 7: 칸이 1만 개라 0.01% 단위만 나타낼 수 있다. 0.005 는 칸 0개, 99.999 는 칸 1만 개로 몰래 반올림됐다
        raise ValueError("percent 는 소수 둘째 자리까지")

    def ids(key: str) -> frozenset[int]:
        value = raw.get(key, [])
        if not isinstance(value, list) or any(isinstance(v, bool) or not isinstance(v, int) or v < 1 for v in value):
            raise ValueError(f"{key} 는 회원 번호(1 이상의 정수) 목록")
        return frozenset(value)
    return Rule(enabled, float(percent), ids("members"), ids("deny"))
