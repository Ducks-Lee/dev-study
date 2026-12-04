"""실험 2의 Python 판. enum에 값을 더해도 match와 if-else는 아무 말 없이 지나간다."""
from enum import Enum


class Grade(Enum):
    REGULAR = 1
    PREMIUM = 2
    STUDENT = 3          # 새로 더함


def limit_match(g: Grade):
    match g:
        case Grade.REGULAR:
            return 3
        case Grade.PREMIUM:
            return 5
    # 맞는 case가 없으면 함수 끝에 닿아 None을 돌려준다


def limit_if(g: Grade):
    if g is Grade.REGULAR:
        return 3
    else:
        return 5


print("match, 빠진 경우 →", limit_match(Grade.STUDENT))
print("if-else 사슬 →", limit_if(Grade.STUDENT))
