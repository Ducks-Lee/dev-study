"""3단계 실험: 클래스와 객체. 바뀌면 안 되는 값을 지키는 방법과 "같다"를 정하는 방법을 Python과 나란히 실행해 비교한다.

사용법 (java-spring/lab/s03_objects 폴더에서):
    python experiment.py                  # 모든 실험
    python experiment.py mutation equality  # 고른 실험만
    python experiment.py --out results.txt

필요한 것
- JDK 25: 환경 변수 JDK25_HOME. 없으면 Gradle이 내려받아 둔 JDK(GRADLE_USER_HOME 또는 ~/.gradle 아래 jdks)에서 찾는다.
  그래도 없으면 lab 폴더에서 ./gradlew -q javaToolchains 를 실행해 Gradle이 찾은 JDK 25의 위치를 보고 JDK25_HOME에 넣는다.
- Python 3.12 이상
- mutation 실험의 끝에서 이 단계의 예제 프로그램을 돌리려고 Gradle로 본 코드(src/main)를 컴파일한다(./gradlew -q :s03_objects:classes).

알아 둘 것
- 이 스크립트가 찾은 JDK 25와 Gradle 툴체인이 고른 JDK 25는 경로와 패치 버전이 다를 수 있다. 결과 첫 줄에 이 스크립트가 쓴 JDK를 적는다.
- 이 스크립트는 JUnit 시험을 돌리지 않는다. 시험은 lab 폴더에서 ./gradlew :s03_objects:test 로 따로 돌린다.

예상한 실패(컴파일 오류 예제)는 기대한 오류 문구로 실패했는지 확인하고 종료 코드와 함께 적는다. 성공해야 할 명령이 실패하면 멈춘다.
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
    "AssignRecordField.java": ["cannot assign a value to final variable price"],
    "AssignFinalField.java": ["cannot assign a value to final variable price"],
    "RecordInstanceField.java": ["field declaration must be static"],
    "RecordExtends.java": ["cannot inherit from final"],
    "StaticContext.java": ["non-static variable last cannot be referenced from a static context"],
    "SwappedTypes.java": ["incompatible types: String cannot be converted to Isbn"],
    "BadReader.java": ["secret has private access in Shelf", "packageOnly is not public in Shelf",
                       "forChildren has protected access in Shelf"],
}


def compile_fail(source: Path, extra: list[str] | None = None, lines_shown: int = 3) -> None:
    """컴파일에 실패해야 하는 예제. 기대한 오류 문구로 실패했는지 확인하고, 종료 코드와 오류 첫 줄들을 적는다."""
    code, _, err = run([tool("javac"), *JAVAC_J,
                        *(extra or []), "-d", str(WORK / "bad"), str(source)])
    if code == 0:
        raise RuntimeError(f"{source.name} 는 컴파일에 실패해야 하는데 성공했다")
    for expected in EXPECTED_ERRORS[source.name]:
        if expected not in err:
            raise RuntimeError(f"{source.name} 가 기대한 오류({expected})가 아닌 다른 이유로 실패했다: {err}")
    out(f"- javac {source.parent.name}/{source.name}: 종료 코드 {code}")
    out(indent(err, lines_shown))


def fail_all(folder: str) -> None:
    out("- Java: 컴파일에 실패해야 하는 예제")
    for source in sorted((PLAIN / folder / "bad").glob("*.java")):
        compile_fail(source)


def gradle_classes() -> Path:
    gradlew = LAB / ("gradlew.bat" if IS_WINDOWS else "gradlew")
    expect_ok("gradle classes", run([str(gradlew), "-q", ":s03_objects:classes"], cwd=LAB))
    return HERE / "build" / "classes" / "java" / "main"


# ---------------------------------------------------------------- 실험들

def exp_mutation() -> None:
    out("## 실험 1. 만든 뒤에 값이 바뀌는 길")
    out("- Java")
    out(indent(java_main(compile_plain("mutation"), "Mutation")))
    fail_all("mutation")
    out("- Python")
    out(indent(python(PLAIN / "mutation" / "mutation.py")))
    out("- 이 단계의 예제 프로그램(library.App, Gradle로 컴파일한 본 코드)")
    out(indent(java_main(gradle_classes(), "library.App")))
    out()


def exp_equality() -> None:
    out("## 실험 2. equals와 hashCode를 잘못 정했을 때")
    out("- Java")
    out(indent(java_main(compile_plain("equality"), "HashBugs")))
    out("- Python")
    out(indent(python(PLAIN / "equality" / "eq_hash.py")))
    out()


def exp_records() -> None:
    out("## 실험 3. record가 만들어 주는 것")
    classes = compile_plain("records")
    out("- Java: 실행")
    out(indent(java_main(classes, "RecordShape")))
    out("- Java: javap -p 로 연 컴파일 결과(RecordShape$BookInfo.class)")
    _, stdout, _ = expect_ok("javap", run([tool("javap"), "-J-Dstdout.encoding=UTF-8", "-J-Duser.language=en", "-p",
                                            str(classes / "RecordShape$BookInfo.class")]))
    out(indent(stdout))
    fail_all("records")
    out()


def exp_entity() -> None:
    out("## 실험 4. 번호로 구별하는 대상(회원)의 같음")
    out("- Java")
    out(indent(java_main(compile_plain("entity"), "EntityEquality")))
    out()


def exp_statics() -> None:
    out("## 실험 5. static 필드와 객체 필드")
    out("- Java")
    out(indent(java_main(compile_plain("statics"), "Statics")))
    fail_all("statics")
    out("- Python")
    out(indent(python(PLAIN / "statics" / "statics.py")))
    out()


def exp_types() -> None:
    out("## 실험 6. 인자 순서 실수와 전용 타입")
    out("- Java")
    out(indent(java_main(compile_plain("types"), "ArgOrder")))
    fail_all("types")
    out("- Python")
    out(indent(python(PLAIN / "types" / "arg_order.py")))
    out()


def exp_access() -> None:
    out("## 실험 7. 접근 제한과 리플렉션")
    src = PLAIN / "access" / "src"
    target = WORK / "access"
    sources = [str(p) for p in sorted(src.rglob("*.java"))]
    expect_ok("javac access", run([tool("javac"), *JAVAC_J,
                                   "-d", str(target), *sources]))
    out("- Java: 실행(다른 패키지 other에서 shelf.Shelf를 씀)")
    out(indent(java_main(target, "other.Peek")))
    out("- Java: 컴파일에 실패해야 하는 예제(다른 패키지에서 private, 패키지 전용, protected 필드 읽기)")
    compile_fail(PLAIN / "access" / "bad" / "other" / "BadReader.java", extra=["-sourcepath", str(src)], lines_shown=9)
    out("- Python")
    out(indent(python(PLAIN / "access" / "access.py")))
    out()


def exp_perf() -> None:
    out("## 실험 8. 필드를 고치기와 새 객체 만들기의 비용")
    out("- Java (15회를 재고 앞 5회를 버린 뒤 10회의 중앙값(가운데 두 값의 평균). 할당 바이트는 이 스레드가 할당한 양을 JVM이 센 값)")
    out(indent(java_main(compile_plain("perf"), "CopyCost", ["-Xmx2g"], ["15"])))
    out("- Python (각각 100만 번, 5회의 중앙값)")
    out(indent(python(PLAIN / "perf" / "copy_cost.py", ["5"])))
    out()


EXPERIMENTS = {
    "mutation": exp_mutation,
    "equality": exp_equality,
    "records": exp_records,
    "entity": exp_entity,
    "statics": exp_statics,
    "types": exp_types,
    "access": exp_access,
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
    out("# 3단계 실험 결과")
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
