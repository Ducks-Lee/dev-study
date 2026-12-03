"""23단계: 서비스를 멈추지 않고 표 구조를 바꾸는 순서(넓히기 → 옮기기 → 좁히기). 도메인 계층(판단만. DB 도 HTTP 도 모른다).

예: 회원 이름 칸 하나(name)를 성(family_name)과 이름(given_name) 두 칸으로 나눈다.

표 구조의 단계(SCHEMA)
  P0  name 만 있다(NOT NULL)
  P1  넓히기: given_name, family_name 을 더한다(비어 있어도 됨). 옛 앱은 새 칸을 모르고, 모르는 칸은 읽지 않으므로 그대로 돈다
  P2  채우기: 이미 있는 행의 새 칸을 name 에서 채운다(작은 묶음으로). 표 구조는 P1 과 같다
  P3  name 의 NOT NULL 을 푼다. 새 칸만 쓰는 앱(v4)이 name 을 비워 둘 수 있게
  P4  좁히기: name 을 지운다

앱 판(APPS)
  v1  name 만 읽고 쓴다
  v2  두 곳에 쓴다(name 과 새 칸). 읽기는 name
  v3  두 곳에 쓴다. 읽기는 새 칸(비어 있으면 name 에서 나눠 읽음)
  v4  새 칸만 읽고 쓴다. 응답의 name 은 새 칸으로 만들어 준다(API 약속은 그대로. 8단계)

한 번에 두 판이 같이 돈다(배포 중 옛 판과 새 판). 그래서 "이 표 구조에서 이 두 판이 같이 돌아도 되는가"를 판단한다.
"""

from dataclasses import dataclass

SCHEMA = ("P0", "P1", "P2", "P3", "P4")
APPS = ("v1", "v2", "v3", "v4")


@dataclass(frozen=True)
class AppNeeds:
    min_schema: str          # 이 판이 쓰는 칸이 모두 있는 가장 이른 단계
    max_schema: str          # 이 판이 쓰는 칸이 아직 남아 있는 가장 늦은 단계
    writes_name: bool        # name 에 쓰는가(안 쓰면 name 이 NOT NULL 인 동안 새 행을 넣지 못한다)
    writes_new: bool         # 새 칸에 쓰는가
    reads_new: bool          # 새 칸을 읽는가


NEEDS = {
    "v1": AppNeeds("P0", "P3", writes_name=True, writes_new=False, reads_new=False),
    "v2": AppNeeds("P1", "P3", writes_name=True, writes_new=True, reads_new=False),
    "v3": AppNeeds("P1", "P3", writes_name=True, writes_new=True, reads_new=True),
    "v4": AppNeeds("P3", "P4", writes_name=False, writes_new=True, reads_new=True),
}


def _i(phase: str) -> int:
    return SCHEMA.index(phase)


def runs_on(app: str, phase: str) -> bool:
    """이 판 혼자 이 표 구조에서 오류 없이 도는가."""
    n = NEEDS[app]
    return _i(n.min_schema) <= _i(phase) <= _i(n.max_schema)


def problems(apps: tuple[str, ...], phase: str) -> list[str]:
    """같이 도는 판들과 표 구조의 문제. 빈 목록이면 안전하다.
    ① 어느 판이든 이 표 구조에서 돌지 못한다(없는 칸을 읽거나 씀)
    ② 새 칸을 읽는 판이 있는데 새 칸에 쓰지 않는 판이 같이 돈다(그 판이 쓴 행은 새 칸이 비거나 낡는다)
    ③ name 을 읽는 판이 있는데 name 에 쓰지 않는 판이 같이 돈다(그 판이 넣은 행은 name 이 비어 옛 판이 틀린 이름을 준다)"""
    out = []
    for a in apps:
        if not runs_on(a, phase):
            out.append(f"{a} 는 {phase} 에서 돌지 못한다")
    if any(NEEDS[a].reads_new for a in apps) and not all(NEEDS[a].writes_new for a in apps):
        out.append("새 칸을 읽는 판과 새 칸에 쓰지 않는 판이 같이 돈다")
    if any(not NEEDS[a].reads_new for a in apps) and not all(NEEDS[a].writes_name for a in apps):
        out.append("name 을 읽는 판과 name 에 쓰지 않는 판이 같이 돈다")
    return out


@dataclass(frozen=True)
class Step:
    kind: str            # "schema"(표 구조 바꾸기), "deploy"(앱 판 바꾸기), "backfill"(채우기)
    target: str          # 표 구조 단계 또는 앱 판
    reversible: bool     # 이 걸음을 되돌릴 수 있는가(데이터를 잃지 않고)
    note: str = ""


# 넓히기 → 옮기기 → 좁히기의 정해진 순서. 배포 걸음 동안에는 앞 판과 뒤 판이 같이 돈다
EXPAND_CONTRACT = (
    Step("schema", "P1", True, "칸 더하기. 되돌리기 = 그 칸 지우기(아직 아무도 읽지 않음)"),
    Step("deploy", "v2", True, "두 곳에 쓰기 시작. 되돌리기 = v1 로 다시 배포"),
    Step("backfill", "P2", True, "v1 이 모두 내려간 뒤에 채운다. v1 이 남아 있으면 그 판이 쓴 행은 다시 낡는다"),
    Step("deploy", "v3", True, "새 칸 읽기. 되돌리기 = v2(두 곳에 쓰고 있으므로 name 도 최신)"),
    Step("schema", "P3", True, "name 의 NOT NULL 풀기. 되돌리기 = 다시 NOT NULL(빈 name 이 아직 없을 때만)"),
    Step("deploy", "v4", True, "name 에 쓰지 않기 시작. 되돌리기 = v3(새 칸을 읽으므로 v4 가 쓴 행도 맞다). "
                               "v4 가 쓴 행은 name 이 비거나 낡아 이 뒤로 v2, v1, NOT NULL 로는 돌아갈 수 없다"),
    Step("schema", "P4", False, "name 지우기. 되돌릴 수 없다(백업에서만)"),
)

BIG_BANG = (
    Step("schema", "P4", False, "한 번에: 칸 더하기, 채우기, name 지우기를 한 트랜잭션에서"),
    Step("deploy", "v4", False, "그다음 새 판 배포. 그사이 v1 이 돈다"),
)


KINDS = ("schema", "deploy", "backfill")
# 표 구조 바꾸기(DDL)가 갈 수 있는 길: 목표 단계 → 지금 있을 수 있는 단계. P2 는 DDL 이 아니라 채우기로만 간다
DDL_FROM = {"P1": ("P0",), "P3": ("P1", "P2"), "P4": ("P3",)}


def walk(plan: tuple[Step, ...], start_app: str = "v1", start_phase: str = "P0") -> list[str]:
    """계획을 처음부터 따라가며 걸음마다 같이 도는 판과 표 구조를 검사한다. 문제를 모두 돌려준다(빈 목록이면 안전한 계획).
    같이 도는 판(problems) 말고도 다음을 본다(교차검토 1회차 1, 2회차 1).
    - 표 구조 바꾸기는 DDL_FROM 의 길만 간다. 채우기는 P1 이나 P2 에서 P2 로만 간다(표 구조를 바꾸지 않는다)
    - 채우기는 name 이 기준인 동안(name 에 쓰는 판만 돌 때), 그리고 새 칸에 쓰는 판만 돌 때 한다
    - 채운 뒤 새 칸에 쓰지 않는 판(v1)이 다시 돌면 채움이 낡는다. 낡은 동안 새 칸을 읽는 판을 배포하면 문제
    - name 에 쓰지 않는 판(v4)을 배포하거나 name 을 지우기(P4) 전에 채움이 끝나 있고 낡지 않아야 한다"""
    app, phase = start_app, start_phase
    fill = "none"            # "none"(아직 안 채움), "done"(채움), "stale"(채운 뒤 옛 판이 다시 씀)
    out = []
    for n, step in enumerate(plan, 1):
        where = f"{n}번째 걸음({step.kind} {step.target})"
        if step.kind not in KINDS:
            raise ValueError(f"모르는 걸음 종류: {step.kind!r}")
        if step.kind == "schema":
            if phase not in DDL_FROM.get(step.target, ()):
                out.append(f"{where}: 표 구조를 {phase} 에서 {step.target} 로 바꿀 수 없다")
            phase = step.target
            together = (app,)
        elif step.kind == "backfill":
            together = (app,)
            if step.target != "P2" or phase not in ("P1", "P2"):
                out.append(f"{where}: 채우기는 P2 로만, P1 이나 P2 에서 한다(지금 {phase})")
            else:
                phase = "P2"
            if not NEEDS[app].writes_name:
                out.append(f"{where}: name 에 쓰지 않는 판({app})이 도는 동안 name 에서 채움(최신 새 칸을 옛 name 으로 덮는다)")
            elif not NEEDS[app].writes_new:
                out.append(f"{where}: 새 칸에 쓰지 않는 판이 도는 동안 채움({app})")
            else:
                fill = "done"
        else:
            together = (app, step.target)      # 배포 중에는 둘이 같이 돈다
            if not NEEDS[step.target].writes_name and fill != "done":
                out.append(f"{where}: 채우기 전에(또는 채움이 낡은 채) name 에 쓰지 않는 판을 배포함")
            if NEEDS[step.target].reads_new and fill == "stale":
                out.append(f"{where}: 채운 뒤 옛 판이 다시 써서 낡은 새 칸을 읽는 판을 배포함(다시 채워야 한다)")
        if step.kind == "schema" and step.target == "P4" and fill != "done":
            out.append(f"{where}: 채우기 전에(또는 채움이 낡은 채) name 을 지움")
        for p in problems(together, phase):
            out.append(f"{where}: {p}")
        if fill == "done" and any(not NEEDS[a].writes_new for a in together):
            fill = "stale"
        if step.kind == "deploy":
            app = step.target
    return out


def check_parts(family: str | None, given: str | None) -> tuple[str | None, str]:
    """두 칸으로 온 이름을 받기 전에 검사한다(2회차 교차검토 4). 받은 두 칸을 join_name 으로 이었다가 split_name 으로
    다시 나누면 같은 두 칸이 나와야 한다. 그래야 name 과 새 칸을 견줄 때(mismatches) 정상 입력이 '다르다'로 세지지 않는다.
    - 앞뒤 빈칸은 지운다. 이름(given)은 비어 있으면 안 된다
    - 성(family)에는 빈칸 글자가 없어야 한다('de la Cruz' 는 받지 않는다. 이 예제의 규칙. 받으려면 나누는 규칙을 바꿔야 한다)
    - 성이 없으면 이름에 빈칸이 없어야 한다(있으면 첫 단어가 성으로 나뉜다)
    틀리면 ValueError. 돌려주는 값은 앞뒤 빈칸을 지운 두 칸."""
    given = (given or "").strip(BLANKS)
    if not given:
        raise ValueError("given_name 이 비어 있다")
    if family is not None:
        family = family.strip(BLANKS)
        if not family or any(c in family for c in BLANKS):
            raise ValueError("family_name 은 빈칸 없는 한 단어여야 한다")
    elif " " in given:
        raise ValueError("family_name 없이 빈칸이 든 given_name 은 받지 않는다")
    return family, given


def split_name(name: str | None) -> tuple[str | None, str | None]:
    """'홍 길동' → ('홍', '길동'). 첫 빈칸에서 나눈다. 빈칸이 없으면 성은 비우고 전부를 이름으로 둔다(한 단어 이름).
    한국 이름처럼 빈칸 없이 붙여 쓴 이름('홍길동')은 나누지 않는다. 성을 추측하면 틀리기 쉽다(남궁, 선우 같은 두 글자 성)."""
    if name is None:
        return None, None
    name = name.strip(BLANKS)
    if " " not in name:
        return None, name
    family, given = name.split(" ", 1)
    return family, given.strip(BLANKS)


# 앞뒤에서 지우는 빈칸 글자. SQL(schema.py 의 btrim)과 같은 글자여야 한다(교차검토 4: Python strip() 은 더 많은 글자를 지웠다)
BLANKS = " \t\r\n"


def join_name(family: str | None, given: str | None) -> str:
    """v4 가 응답의 name 을 만드는 방법. split_name 의 반대(빈칸 하나로 잇기)."""
    return " ".join(p for p in (family, given) if p)
