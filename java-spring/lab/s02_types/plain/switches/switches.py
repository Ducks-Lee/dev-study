"""실험 7의 Python 쪽. match 문은 빠진 경우를 실행 전에 알려 주지 않는다."""
from enum import Enum


class Grade(Enum):
    REGULAR = 1
    PREMIUM = 2
    STAFF = 3


def limit(grade: Grade) -> int:
    match grade:
        case Grade.REGULAR:
            return 3
        case Grade.PREMIUM:
            return 5
    # STAFF 를 빠뜨려도 실행은 되고, 함수는 None 을 돌려준다


for g in Grade:
    print(g.name, ":", limit(g))
