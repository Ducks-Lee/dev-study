"""4단계 실험: 상속, 인터페이스, 다형성. 어느 메서드가 불리는지, 새 종류가 생겼을 때 컴파일러가 알려 주는지,
상속이 깨지기 쉬운 곳과 합성으로 피하는 방법을 Python과 나란히 실행해 비교한다.

사용법 (java-spring/lab/s04_inheritance 폴더에서):
    python experiment.py                     # 모든 실험
    python experiment.py dispatch exhaustive # 고른 실험만
    python experiment.py --out my_results.txt   # 결과를 파일로도 남긴다. results.txt 를 주면 저장소의 기록을 덮어쓴다

필요한 것
- JDK 25: 환경 변수 JDK25_HOME. 없으면 Gradle이 내려받아 둔 JDK(GRADLE_USER_HOME 또는 ~/.gradle 아래 jdks)에서 찾는다.
  그래도 없으면 lab 폴더에서 ./gradlew -q javaToolchains 를 실행해 Gradle이 찾은 JDK 25의 위치를 보고 JDK25_HOME에 넣는다.
- Python 3.12 이상
- dispatch 실험의 끝에서 이 단계의 예제 프로그램을 돌리려고 Gradle로 본 코드(src/main)를 컴파일한다(./gradlew -q :s04_inheritance:classes).

알아 둘 것
- 이 스크립트가 찾은 JDK 25와 Gradle 툴체인이 고른 JDK 25는 경로와 패치 버전이 다를 수 있다. 결과 첫 줄에 이 스크립트가 쓴 JDK를 적는다.
- 이 스크립트는 JUnit 시험을 돌리지 않는다. 시험은 lab 폴더에서 ./gradlew :s04_inheritance:test 로 따로 돌린다
  (Windows PowerShell에서는 .\\gradlew.bat :s04_inheritance:test).

출력만 하는 것과 검증하는 것
- 예상한 실패(컴파일 오류 예제)는 기대한 오류 문구로 실패했는지 확인하고 종료 코드와 함께 적는다. 성공해야 할 명령이 실패하면 멈춘다.
- 실험 2는 나(따로 컴파일)의 곳마다 종료 코드와 오류 문구, 다(한 번에 컴파일)의 실패, 라(학생을 넣어 실행)의 곳마다 결과
  (Runner가 비교), 마(본 코드 복사본)의 방법별 오류 개수를 기대값과 비교하고, 다르면 멈춘다.
- 그 밖의 실험(1, 3–8)의 실행 결과 숫자와 문장은 출력만 한다. 기대값과의 비교는 문서의 예상 표에서 사람이 한다.
javac로 직접 만든 .class 파일은 이 폴더의 out/ 아래에 만든다. out/ 은 git에 넣지 않는다.
"""

from __future__ import annotations

import argparse
import glob
import locale
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
LAB = HERE.parent
PLAIN = HERE / "plain"
WORK = HERE / "out"
IS_WINDOWS = os.name == "nt"
EXE = ".exe" if IS_WINDOWS else ""
HOME = str(Path.home())

# JVM이 내는 메시지를 UTF-8로 받기 위한 옵션(1단계 실험 8 참고).
UTF8_OUT = ["-Dstdout.encoding=UTF-8", "-Dstderr.encoding=UTF-8"]
# javac 옵션: 메시지를 UTF-8로, 언어를 영어로 고정한다. 컴파일 오류 예제는 영어 오류 문구로 판별하므로,
# 컴퓨터의 언어 설정(예: 일본어)에 따라 javac 메시지가 바뀌면 판별이 틀린다.
JAVAC_J = ["-J-Dstdout.encoding=UTF-8", "-J-Dstderr.encoding=UTF-8", "-J-Duser.language=en", "-J-Duser.country=US"]
# Python 예제의 출력도 UTF-8로 받는다.
PY_ENV = {**os.environ, "PYTHONIOENCODING": "utf-8"}

lines: list[str] = []


def out(text: str = "") -> None:
    # 공개 저장소에 올리는 결과 파일에 사용자 폴더 이름이 들어가지 않도록 ~ 로 바꾼다.
    text = text.replace(HOME, "~").replace(str(HERE), ".")
    print(text)
    lines.append(text)


def decode(data: bytes) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode(locale.getencoding(), errors="replace")


# ---------------------------------------------------------------- JDK 찾기 (1단계 실험 스크립트와 같은 방법)

def jdk_home(path: Path) -> Path | None:
    for home in (path, path / "Contents" / "Home"):
        if (home / "bin" / f"java{EXE}").exists() and (home / "bin" / f"javac{EXE}").exists():
            return home
    return None


def feature_version(home: Path) -> int | None:
    proc = subprocess.run([str(home / "bin" / f"java{EXE}"), "-version"], capture_output=True)
    for token in decode(proc.stderr).split('"')[1:2]:
        head = token.split(".")[0]
        return int(head) if head.isdigit() else None
    return None


def find_jdk25() -> Path:
    env = os.environ.get("JDK25_HOME")
    candidates = [Path(env)] if env else []
    gradle_home = Path(os.environ.get("GRADLE_USER_HOME", Path.home() / ".gradle"))
    candidates += [Path(p) for p in sorted(glob.glob(str(gradle_home / "jdks" / "*25*")))]
    for candidate in candidates:
        home = jdk_home(candidate) if candidate.is_dir() else None
        if home and feature_version(home) == 25:
            return home
        if env and candidate == Path(env):
            sys.exit(f"JDK25_HOME={env} 는 JDK 25가 아니거나 javac가 없다.")
    sys.exit("JDK 25를 찾지 못했다. lab 폴더에서 ./gradlew -q javaToolchains 로 JDK 25 위치를 보고 JDK25_HOME에 넣는다.")


JDK25: Path


def tool(name: str) -> str:
    return str(JDK25 / "bin" / f"{name}{EXE}")


def run(cmd: list[str], cwd: Path | None = None, env: dict | None = None) -> tuple[int, str, str]:
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, env=env)
    return proc.returncode, decode(proc.stdout), decode(proc.stderr)


def expect_ok(label: str, result: tuple[int, str, str]) -> tuple[int, str, str]:
    code, stdout, err = result
    if code != 0:
        raise RuntimeError(f"{label} 실패 (종료 코드 {code})\n{stdout}\n{err}")
    return result


def indent(text: str, n: int | None = None) -> str:
    rows = text.strip().splitlines()
    if n is not None:
        rows = rows[:n]
    return "\n".join("    " + row for row in rows)


def compile_plain(folder: str, extra: list[str] | None = None, dest: str | None = None) -> Path:
    """plain/<folder>/*.java 를 out/<dest> 에 컴파일한다. 성공해야 한다."""
    target = WORK / (dest or folder)
    sources = [str(p) for p in sorted((PLAIN / folder).glob("*.java"))]
    expect_ok(f"javac {folder}", run([tool("javac"), *JAVAC_J,
                                      *(extra or []), "-d", str(target), *sources]))
    return target


def java_main(classes: Path, main: str, jvm: list[str] | None = None, args: list[str] | None = None) -> str:
    _, stdout, _ = expect_ok(f"java {main}", run([tool("java"), *UTF8_OUT, *(jvm or []), "-cp", str(classes), main, *(args or [])]))
    return stdout


def python(script: Path, args: list[str] | None = None) -> str:
    _, stdout, _ = expect_ok(f"python {script.name}", run([sys.executable, str(script), *(args or [])], env=PY_ENV))
    return stdout


# 컴파일에 실패해야 하는 예제마다 오류 문구에 모두 들어 있어야 할 글자들. 다른 이유로 실패하면 멈춘다.
EXPECTED_ERRORS = {
    "OverridePrivate.java": ["method does not override or implement a method from a supertype"],
    "OverrideTypo.java": ["method does not override or implement a method from a supertype"],
    "WeakerAccess.java": ["attempting to assign weaker access privileges"],
    "Conflict.java": ["inherits unrelated defaults for channel()"],
    "InterfaceState.java": ["cannot assign a value to static final variable count"],
}


def compile_fail(source: Path, extra: list[str] | None = None, lines_shown: int = 4) -> None:
    """컴파일에 실패해야 하는 예제. 기대한 오류 문구로 실패했는지 확인하고, 종료 코드와 오류 첫 줄들을 적는다."""
    code, _, err = run([tool("javac"), *JAVAC_J,
                        *(extra or []), "-d", str(WORK / "bad"), str(source)])
    if code == 0:
        raise RuntimeError(f"{source.name} 는 컴파일에 실패해야 하는데 성공했다")
    for expected in EXPECTED_ERRORS[source.name]:
        if expected not in err:
            raise RuntimeError(f"{source.name} 가 기대한 오류({expected})가 아닌 다른 이유로 실패했다: {err}")
    out(f"- javac {source.parent.parent.name}/bad/{source.name}: 종료 코드 {code}")
    out(indent(err, lines_shown))


def fail_all(folder: str) -> None:
    out("- Java: 컴파일에 실패해야 하는 예제")
    for source in sorted((PLAIN / folder / "bad").glob("*.java")):
        compile_fail(source)


def gradle_classes() -> Path:
    gradlew = LAB / ("gradlew.bat" if IS_WINDOWS else "gradlew")
    expect_ok("gradle classes", run([str(gradlew), "-q", ":s04_inheritance:classes"], cwd=LAB))
    return HERE / "build" / "classes" / "java" / "main"


def javac(sources: list[Path], dest: Path, classpath: Path | None = None) -> tuple[int, str, str]:
    cp = ["-cp", str(classpath)] if classpath else []
    return run([tool("javac"), *JAVAC_J, *cp, "-d", str(dest), *[str(s) for s in sources]])


# ---------------------------------------------------------------- 실험들

def exp_dispatch() -> None:
    out("## 실험 1. 어느 메서드가 불리는가")
    out("- Java")
    out(indent(java_main(compile_plain("dispatch"), "Dispatch")))
    fail_all("dispatch")
    out("- Python")
    out(indent(python(PLAIN / "dispatch" / "dispatch.py")))
    out("- 이 단계의 예제 프로그램(library.App, Gradle로 컴파일한 본 코드)")
    out(indent(java_main(gradle_classes(), "library.App")))
    out()


# 나의 기대 결과: 이 세 곳만 컴파일 오류(빠짐 검사), 나머지는 종료 코드 0에 경고 없음
SITES_EXPECTED_FAIL = {
    "Site3SwitchExpr.java": "the switch expression does not cover all possible input values",
    "Site6SealedSwitch.java": "the switch expression does not cover all possible input values",
    "Site9SealedSwitchStatement.java": "the switch statement does not cover all possible input values",
}
# 마의 기대 결과: 방법마다 컴파일 오류 개수
SENIOR_EXPECTED_ERRORS = {"A": 0, "B": 0, "C": 0, "D": 3}

SITES = {
    "Site1IfElse.java": "1. if-else 사슬",
    "Site2OldSwitch.java": "2. 옛 switch 문(콜론), default 없음",
    "Site3SwitchExpr.java": "3. switch 식, default 없음",
    "Site4SwitchDefault.java": "4. switch 식, default 있음",
    "Site5EnumMethod.java": "5. enum 상수 안의 메서드",
    "Site6SealedSwitch.java": "6. sealed 패턴 switch 식, default 없음",
    "Site7InstanceofChain.java": "7. instanceof 사슬",
    "Site8OldSwitchStatementArrow.java": "8. enum 화살표 switch 문(패턴 없음), default 없음",
    "Site9SealedSwitchStatement.java": "9. sealed 패턴 switch 문, default 없음",
}


def exp_exhaustive() -> None:
    out("## 실험 2. 새 종류(학생)를 더했을 때 컴파일러가 알려 주는가")
    base = PLAIN / "exhaustive"
    v1, v2, sites = base / "v1", base / "v2", base / "sites"
    all_sites = sorted(sites.glob("*.java"))

    out("- 가. 처음 판(v1)으로 모두 컴파일하고 우수 회원을 넣어 실행")
    a = WORK / "exh_v1"
    expect_ok("javac v1", javac([*sorted(v1.glob("*.java")), *all_sites, base / "Runner.java"], a))
    out(indent(java_main(a, "Runner")))

    out("- 나. 바뀐 판(v2)에 대해 고르는 곳을 하나씩 따로 컴파일(-Xlint:all)")
    v2_base = WORK / "exh_v2_base"
    v2_types = [p for p in sorted(v2.glob("*.java")) if p.name != "GradeWithLimit.java"]
    expect_ok("javac v2 types", javac(v2_types, v2_base))
    code, _, err = javac([v2 / "GradeWithLimit.java"], WORK / "exh_v2_limit")
    out(f"  - v2/GradeWithLimit.java(학생 상수에 한도 메서드 없음): 종료 코드 {code}")
    if code == 0 or "is abstract; cannot be instantiated" not in err:
        raise RuntimeError(f"GradeWithLimit v2 는 기대한 오류로 실패해야 한다: {err}")
    out(indent(err, 3))
    expect_ok("javac v1 GradeWithLimit", javac([v1 / "GradeWithLimit.java"], v2_base))
    for site in all_sites:
        code, _, err = run([tool("javac"), *JAVAC_J, "-Xlint:all", "-cp", str(v2_base),
                            "-d", str(WORK / "exh_v2_sites"), str(site)])
        label = SITES[site.name]
        first = err.strip().splitlines()[0] if err.strip() else "(경고 없음)"
        if site.name == "Site5EnumMethod.java":
            label += " (부르는 곳은 v1 GradeWithLimit에 대해 컴파일. v2에서 실패하는 것은 위의 enum 선언)"
        out(f"  - {label}: 종료 코드 {code}, {first}")
        want = SITES_EXPECTED_FAIL.get(site.name)
        if want is None and (code != 0 or err.strip()):
            raise RuntimeError(f"{site.name} 는 종료 코드 0, 경고 없음이어야 한다: {code} {err}")
        if want is not None and (code == 0 or want not in err):
            raise RuntimeError(f"{site.name} 는 '{want}' 오류로 실패해야 한다: {code} {err}")
    out("  - 확인: 3, 6, 9번만 기대한 빠짐 검사 오류로 실패, 나머지 여섯 곳은 종료 코드 0에 경고 없음")

    out("- 다. 한 번에 모두 컴파일하면(v2 + 모든 고르는 곳, GradeWithLimit 빼고) 보이는 오류")
    code, _, err = javac([*v2_types, *[s for s in all_sites if s.name != "Site5EnumMethod.java"]], WORK / "exh_v2_all")
    out(f"  - 종료 코드 {code}")
    out(indent(err))
    if code == 0 or "does not cover all possible input values" not in err:
        raise RuntimeError(f"한 번에 컴파일하면 빠짐 검사 오류로 실패해야 한다: {code} {err}")

    out("- 라. 고르는 곳은 처음 판(v1)으로 컴파일한 그대로 두고, 등급 클래스만 바뀐 판(v2)으로 바꿔 학생을 넣어 실행")
    sep = WORK / "exh_sep"
    expect_ok("javac v1 + sites", javac([*sorted(v1.glob("*.java")), *all_sites], sep))
    expect_ok("javac v2 types only", javac(v2_types, sep, classpath=sep))
    expect_ok("javac runner", javac([base / "Runner.java"], sep, classpath=sep))
    # Runner가 기대 결과와 비교한다. 다른 곳이 있으면 종료 코드 1로 끝나고, java_main이 이 스크립트를 멈춘다.
    out(indent(java_main(sep, "Runner", args=["student"])))

    out("- 마. 이 단계의 본 코드(src/main)를 복사해 새 등급(경로 우대, 한도 3권, 할인 20%)을 방법마다 더하고 컴파일")
    for label, patch in SENIOR_PATCHES:
        dest = WORK / "senior" / label.split(".")[0]
        shutil.copytree(HERE / "src" / "main" / "java", dest / "src")
        changed = patch(dest / "src" / "library")
        sources = sorted((dest / "src").rglob("*.java"))
        code, _, err = javac(sources, dest / "classes")
        errors = [row for row in err.splitlines() if ": error:" in row]
        out(f"  - {label}: 고친 것은 {changed}, 종료 코드 {code}, 컴파일 오류 {len(errors)}개")
        for row in errors:
            out("      " + row.replace(str(dest), "<복사본>"))
        want = SENIOR_EXPECTED_ERRORS[label.split(".")[0]]
        if len(errors) != want or (code == 0) != (want == 0):
            raise RuntimeError(f"{label}: 컴파일 오류 {want}개를 기대했는데 {len(errors)}개, 종료 코드 {code}")
        if want and not all("MembershipRules.java" in r and "does not cover all possible input values" in r for r in errors):
            raise RuntimeError(f"{label}: 오류가 모두 MembershipRules의 빠짐 검사여야 한다: {errors}")

    out("- Python")
    py = python(base / "exhaustive.py")
    out(indent(py))
    if "None" not in py:
        raise RuntimeError("Python match 예제는 맞는 갈래가 없을 때 None 이어야 한다")
    out()


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    if text.count(old) != 1:
        raise RuntimeError(f"{path.name} 에서 바꿀 곳을 하나로 찾지 못했다: {old!r}")
    path.write_text(text.replace(old, new), encoding="utf-8")


SENIOR_POLICY = """package library.inherit;

import java.time.LocalDate;

public class SeniorPolicy extends GradePolicy {
    @Override protected int rentalLimit(LocalDate on) { return 3; }
    @Override protected int discountPercent(LocalDate on) { return 20; }
    @Override public String name() { return "경로"; }
}
"""

SENIOR_MEMBERSHIP = """package library.strategy;

import java.time.LocalDate;

public record SeniorMembership() implements MembershipPolicy {
    @Override public int rentalLimit(LocalDate on) { return 3; }
    @Override public int discountPercent(LocalDate on) { return 20; }
    @Override public String name() { return "경로"; }
}
"""


def _senior_inherit(lib: Path) -> str:
    (lib / "inherit" / "SeniorPolicy.java").write_text(SENIOR_POLICY, encoding="utf-8")
    return "새 파일 1개(SeniorPolicy), 기존 파일 0개"


def _senior_strategy(lib: Path) -> str:
    (lib / "strategy" / "SeniorMembership.java").write_text(SENIOR_MEMBERSHIP, encoding="utf-8")
    return "새 파일 1개(SeniorMembership), 기존 파일 0개"


def _senior_enum(lib: Path) -> str:
    _edit(lib / "enumrule" / "GradeRule.java", 'STUDENT("학생", 3, 50);',
          'STUDENT("학생", 3, 50),' + chr(10) + '    SENIOR("경로", 3, 20);')
    return "기존 파일 1개(GradeRule에 상수 한 줄)"


def _senior_sealed(lib: Path) -> str:
    f = lib / "sealed" / "Membership.java"
    _edit(f, "permits Membership.Regular, Membership.Premium, Membership.Student",
          "permits Membership.Regular, Membership.Premium, Membership.Student, Membership.Senior")
    _edit(f, "    /** 학생 회원.",
          "    record Senior() implements Membership {" + chr(10) + "    }" + chr(10) + chr(10) + "    /** 학생 회원.")
    return "기존 파일 1개(Membership에 종류만 더하고 규칙은 아직 안 씀)"


SENIOR_PATCHES = [
    ("A. 상속", _senior_inherit),
    ("B. 인터페이스", _senior_strategy),
    ("C. enum", _senior_enum),
    ("D. sealed", _senior_sealed),
]


def exp_fragile() -> None:
    out("## 실험 3. 상속이 부모의 내부 구현에 묶이는 곳")
    out("- 가. 넣은 횟수 세기(Java)")
    out(indent(java_main(compile_plain("fragile/counting", dest="fragile_counting"), "Counting")))
    out("- 가. 넣은 횟수 세기(Python)")
    out(indent(python(PLAIN / "fragile" / "counting" / "counting.py")))
    out("- 나. 부모 클래스에 메서드가 새로 생김: 자식(CheckedShelf, ComposedShelf)은 처음 판 Shelf로 컴파일한 그대로 두고, Shelf만 바뀐 판으로 바꿈")
    shelf = PLAIN / "fragile" / "shelf"
    d = WORK / "shelf"
    expect_ok("javac shelf v1 + child", javac([shelf / "v1" / "Shelf.java", *sorted((shelf / "child").glob("*.java"))], d))
    expect_ok("javac shelf v2", javac([shelf / "v2" / "Shelf.java"], d))
    expect_ok("javac shelf runner", javac([shelf / "Runner.java"], d, classpath=d))
    out(indent(java_main(d, "Runner")))
    out()


def exp_ctor() -> None:
    out("## 실험 4. 생성자에서 다시 정의한 메서드를 부를 때")
    out("- Java")
    out(indent(java_main(compile_plain("ctor"), "CtorCall")))
    out("- Python")
    out(indent(python(PLAIN / "ctor" / "ctor_call.py")))
    out()


def exp_equals() -> None:
    out("## 실험 5. 칸을 더한 자식 클래스와 equals")
    out("- Java")
    out(indent(java_main(compile_plain("equalsinherit"), "EqualsInherit")))
    out()


def exp_defaults() -> None:
    out("## 실험 6. default 메서드가 겹칠 때")
    out("- Java")
    out(indent(java_main(compile_plain("defaults"), "Defaults")))
    fail_all("defaults")
    out("- Python")
    out(indent(python(PLAIN / "defaults" / "defaults.py")))
    out()


def exp_member() -> None:
    out("## 실험 7. 등급을 회원의 클래스로 둘 때와 회원이 가진 값으로 둘 때")
    out("- Java")
    out(indent(java_main(compile_plain("memberclass"), "MemberClass")))
    out()


def exp_perf() -> None:
    out("## 실험 8. 고르는 방법에 따른 호출 비용")
    out("- Java (원소 100만 개 × 20바퀴를 25회 재고 앞 5회를 버린 뒤 20회의 중앙값(가운데 두 값의 평균)을 호출 한 번당 ns로)")
    out(indent(java_main(compile_plain("perf"), "CallCost", ["-Xmx1g"], ["25"])))
    out("- Python (원소 100만 개 × 1바퀴, 5회의 중앙값)")
    out(indent(python(PLAIN / "perf" / "call_cost.py", ["5"])))
    out()


EXPERIMENTS = {
    "dispatch": exp_dispatch,
    "exhaustive": exp_exhaustive,
    "fragile": exp_fragile,
    "ctor": exp_ctor,
    "equals": exp_equals,
    "defaults": exp_defaults,
    "member": exp_member,
    "perf": exp_perf,
}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("names", nargs="*", help=f"고를 실험: {', '.join(EXPERIMENTS)}")
    parser.add_argument("--out", help="결과를 이 파일에도 쓴다")
    args = parser.parse_args()
    names = args.names or list(EXPERIMENTS)
    unknown = [n for n in names if n not in EXPERIMENTS]
    if unknown:
        parser.error(f"모르는 실험: {unknown}")

    global JDK25
    JDK25 = find_jdk25()
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)

    _, _, version = run([tool("java"), "-version"])
    out("# 4단계 실험 결과")
    out(f"- 운영체제: {sys.platform}, Python {sys.version.split()[0]}")
    out(f"- JDK 25: {JDK25} ({version.splitlines()[0].strip()})")
    out()
    for name in names:
        EXPERIMENTS[name]()

    if args.out:
        Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
