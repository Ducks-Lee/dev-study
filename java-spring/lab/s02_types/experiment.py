"""2단계 실험: Java의 타입과 기본 문법을 Python과 나란히 실행해 비교한다.

사용법 (java-spring/lab/s02_types 폴더에서):
    python experiment.py                  # 모든 실험
    python experiment.py money dates      # 고른 실험만
    python experiment.py --out results.txt

필요한 것
- JDK 25: 환경 변수 JDK25_HOME. 없으면 Gradle이 내려받아 둔 JDK(GRADLE_USER_HOME 또는 ~/.gradle 아래 jdks)에서 찾는다.
  그래도 없으면 lab 폴더에서 ./gradlew -q javaToolchains 를 실행해 Gradle이 찾은 JDK 25의 위치를 보고 JDK25_HOME에 넣는다.
- Python 3.12 이상
- money 실험은 Gradle로 이 단계의 본 코드(src/main)를 컴파일한 뒤 실행한다(./gradlew -q :s02_types:classes).
- Windows에서 Python의 zoneinfo는 시간대 자료를 찾지 못하면 tzdata 패키지가 필요하다(pip install tzdata).

알아 둘 것
- 이 스크립트가 찾은 JDK 25와 Gradle 툴체인이 고른 JDK 25는 경로와 패치 버전이 다를 수 있다. 결과 첫 줄에 이 스크립트가 쓴 JDK를 적는다.
- 이 스크립트는 JUnit 시험을 돌리지 않는다. 시험은 lab 폴더에서 ./gradlew :s02_types:test 로 따로 돌린다.

예상한 실패(컴파일 오류 예제 등)는 결과에 종료 코드와 함께 적는다. 성공해야 할 명령이 실패하면 멈춘다.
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
    expect_ok(f"javac {folder}", run([tool("javac"), "-J-Dstdout.encoding=UTF-8", "-J-Dstderr.encoding=UTF-8",
                                      *(extra or []), "-d", str(target), *sources]))
    return target


def java_main(classes: Path, main: str, jvm: list[str] | None = None, args: list[str] | None = None) -> str:
    _, stdout, _ = expect_ok(f"java {main}", run([tool("java"), *UTF8_OUT, *(jvm or []), "-cp", str(classes), main, *(args or [])]))
    return stdout


def python(script: Path, args: list[str] | None = None) -> str:
    _, stdout, _ = expect_ok(f"python {script.name}", run([sys.executable, str(script), *(args or [])], env=PY_ENV))
    return stdout


# 컴파일에 실패해야 하는 예제마다 오류 문구에 들어 있어야 할 글자. 다른 이유로 실패하면 멈춘다.
EXPECTED_ERRORS = {
    "NarrowDouble.java": "possible lossy conversion from double to int",
    "NarrowLong.java": "possible lossy conversion from long to int",
    "Uninitialized.java": "might not have been initialized",
    "VarNull.java": "cannot infer type for local variable",
    "VarReassign.java": "String cannot be converted to int",
    "IntegerVsLong.java": "incomparable types",
    "MissingCase.java": "does not cover all possible input values",
}


def compile_fail(source: Path) -> None:
    """컴파일에 실패해야 하는 예제. 기대한 오류 문구로 실패했는지 확인하고, 종료 코드와 오류 첫 줄들을 적는다."""
    code, _, err = run([tool("javac"), "-J-Dstdout.encoding=UTF-8", "-J-Dstderr.encoding=UTF-8",
                        "-d", str(WORK / "bad"), str(source)])
    if code == 0:
        raise RuntimeError(f"{source.name} 는 컴파일에 실패해야 하는데 성공했다")
    expected = EXPECTED_ERRORS[source.name]
    if expected not in err:
        raise RuntimeError(f"{source.name} 가 기대한 오류({expected})가 아닌 다른 이유로 실패했다: {err}")
    out(f"- javac {source.parent.name}/{source.name}: 종료 코드 {code}")
    out(indent(err, 3))


# ---------------------------------------------------------------- 실험들

def exp_equality() -> None:
    out("## 실험 1. == 와 equals")
    classes = compile_plain("equality")
    out("- Java (JDK 25, 기본 설정)")
    out(indent(java_main(classes, "Equality")))
    out("- Java, -XX:AutoBoxCacheMax=1000 (Integer 캐시 위쪽 끝을 늘림): Integer 줄만")
    text = java_main(classes, "Equality", ["-XX:AutoBoxCacheMax=1000"])
    out(indent("\n".join(row for row in text.splitlines() if row.startswith("Integer 128 =="))))
    out("- Python")
    out(indent(python(PLAIN / "equality" / "equality.py")))
    out()


def exp_nulls() -> None:
    out("## 실험 2. null 과 자동 언박싱")
    out("- Java, javac 기본(지역 변수 이름을 class 파일에 넣지 않음)")
    plain = compile_plain("nulls", dest="nulls")
    out(indent(java_main(plain, "Unboxing")))
    out("- Java, javac -g (지역 변수 이름까지 넣음. 이 저장소의 Gradle 빌드도 이름 표를 넣었다)")
    debug = compile_plain("nulls", extra=["-g"], dest="nulls-g")
    text = java_main(debug, "Unboxing")
    out(indent("\n".join(row for row in text.splitlines() if "NPE" in row)))
    out("- Java, -g 컴파일 + 실행 옵션 -XX:-ShowCodeDetailsInExceptionMessages (자세한 NPE 메시지 끔)")
    text = java_main(debug, "Unboxing", ["-XX:-ShowCodeDetailsInExceptionMessages"])
    out(indent("\n".join(row for row in text.splitlines() if "NPE" in row)))
    out("- Java: 컴파일에 실패해야 하는 예제")
    for source in sorted((PLAIN / "nulls" / "bad").glob("*.java")):
        compile_fail(source)
    out("- Python")
    out(indent(python(PLAIN / "nulls" / "unboxing.py")))
    out()


def exp_ints() -> None:
    out("## 실험 3. 정수: 넘침, 나눗셈, 나머지")
    out("- Java")
    out(indent(java_main(compile_plain("ints"), "Ints")))
    out("- Python")
    out(indent(python(PLAIN / "ints" / "ints.py")))
    out()


def exp_casts() -> None:
    out("## 실험 4. 형 변환과 컴파일러가 막는 실수")
    out("- Java: 직접 쓴 형 변환(실행)")
    out(indent(java_main(compile_plain("casts"), "Casts")))
    out("- Java: 컴파일에 실패해야 하는 예제")
    for source in sorted((PLAIN / "casts" / "bad").glob("*.java")):
        compile_fail(source)
    out("- Python: 값을 넣지 않은 변수 읽기, 타입 힌트와 다른 값")
    out(indent(python(PLAIN / "casts" / "uninitialized.py")))
    out()


def exp_money() -> None:
    out("## 실험 5. 돈: double 과 BigDecimal")
    out("- Java")
    out(indent(java_main(compile_plain("money"), "Money")))
    out("- Python")
    out(indent(python(PLAIN / "money" / "money.py")))
    gradlew = LAB / ("gradlew.bat" if IS_WINDOWS else "gradlew")
    expect_ok("gradle classes", run([str(gradlew), "-q", ":s02_types:classes"], cwd=LAB))
    classes = HERE / "build" / "classes" / "java" / "main"
    out("- 연체료 세 방식 비교 1 (FeeScan: 정가 10원부터 200,000원까지 10원 간격 × 연체 1일부터 30일까지 × 일반·우수 회원)")
    out(indent(java_main(classes, "library.FeeScan", args=["200000", "10", "30"])))
    out("- 연체료 세 방식 비교 2 (FeeScan: 정가 1원부터 5,000원까지 1원 간격(홀수 정가 포함) × 연체 1일부터 200일까지(상한에 닿는 일수 포함) × 일반·우수 회원)")
    out(indent(java_main(classes, "library.FeeScan", args=["5000", "1", "200"])))
    out("- 예제 프로그램 (정가 23,500원, 2026-11-20 대여, 2026-12-06T15:30Z 반납)")
    out(indent(java_main(classes, "library.App")))
    out()


def exp_dates() -> None:
    out("## 실험 6. 날짜와 시각")
    classes = compile_plain("dates")
    for zone in (None, "UTC"):
        label = "JVM 기본 시간대(이 컴퓨터 설정)" if zone is None else f"-Duser.timezone={zone}"
        out(f"- Java, {label}")
        jvm = [f"-Duser.timezone={zone}"] if zone else []
        out(indent(java_main(classes, "Dates", jvm)))
    out("- Python")
    out(indent(python(PLAIN / "dates" / "dates.py")))
    out()


def exp_switches() -> None:
    out("## 실험 7. switch 문과 switch 식")
    out("- Java")
    classes = compile_plain("switches")
    out(indent(java_main(classes, "Switches")))
    out(indent(java_main(classes, "WithDefault")))
    out("- Java: javac -Xlint:fallthrough 로 다시 컴파일했을 때의 경고")
    _, _, err = expect_ok("javac -Xlint:fallthrough", run([tool("javac"), "-J-Dstdout.encoding=UTF-8", "-J-Dstderr.encoding=UTF-8",
                                                           "-Xlint:fallthrough", "-d", str(WORK / "switches-lint"),
                                                           str(PLAIN / "switches" / "Switches.java")]))
    out(indent(err or "(경고 없음)", 4))
    out("- Java: 컴파일에 실패해야 하는 예제")
    for source in sorted((PLAIN / "switches" / "bad").glob("*.java")):
        compile_fail(source)
    out("- Python")
    out(indent(python(PLAIN / "switches" / "switches.py")))
    out()


def exp_perf() -> None:
    out("## 실험 8. 타입 선택과 속도, 메모리")
    out("- Java (값 500만 개 합계를 15회 재고, 앞 5회를 버린 뒤 10회의 중앙값(가운데 두 값의 평균). 글자 이어 붙이기는 5회 중 앞 1회를 버리고 4회의 중앙값)")
    out(indent(java_main(compile_plain("perf"), "Perf", ["-Xmx2g"], ["15"])))
    out("- Python (같은 합계를 5회 재서 중앙값)")
    out(indent(python(PLAIN / "perf" / "perf.py", ["5"])))
    out()


EXPERIMENTS = {
    "equality": exp_equality,
    "nulls": exp_nulls,
    "ints": exp_ints,
    "casts": exp_casts,
    "money": exp_money,
    "dates": exp_dates,
    "switches": exp_switches,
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
    out("# 2단계 실험 결과")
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
