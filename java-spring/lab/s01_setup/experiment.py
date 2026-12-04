"""1단계 실험: Java 프로그램이 만들어지고 실행되는 과정을 Python과 비교한다.

사용법 (java-spring/lab/s01_setup 폴더에서):
    python experiment.py                 # 모든 실험
    python experiment.py version startup # 고른 실험만
    python experiment.py --out results.txt

필요한 것
- JDK 25: 환경 변수 JDK25_HOME. 없으면 Gradle이 내려받아 둔 JDK(GRADLE_USER_HOME 또는 ~/.gradle 아래 jdks)에서 찾는다.
  그래도 없으면 lab 폴더에서 ./gradlew -q javaToolchains 를 실행해 Gradle이 찾은 JDK 25의 위치를 보고 JDK25_HOME에 넣는다.
  찾은 JDK가 정말 25인지 java -version 으로 확인하고, 아니면 멈춘다.
- JDK 17: 환경 변수 JDK17_HOME. 없으면 "옛 JDK" 실험(version, compact, encoding의 일부)은 건너뛴다.
- Python 3.12 이상

주의
- gradle 실험은 맨 처음에 ./gradlew --stop 으로 같은 Gradle 버전(9.9.3)의 데몬을 모두 멈춘다.
  같은 컴퓨터에서 이 버전으로 다른 빌드가 돌고 있으면 gradle 실험은 빼고 돌린다.
- 예상한 실패(옛 JDK로 실행하기 등)는 결과에 종료 코드와 함께 적는다. 예상하지 않은 실패가 나면 멈춘다.

javac로 직접 만든 .class 파일은 이 폴더의 out/ 아래에 만들고, 실험이 끝나도 남겨 둔다.
Gradle의 build/ 폴더는 gradle 실험의 clean 이 지우므로 쓰지 않는다. out/ 과 build/ 는 git에 넣지 않는다.
"""

from __future__ import annotations

import argparse
import glob
import locale
import os
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
LAB = HERE.parent
PLAIN = HERE / "plain"
WORK = HERE / "out"
IS_WINDOWS = os.name == "nt"
EXE = ".exe" if IS_WINDOWS else ""

# JVM이 내는 메시지(오류 포함)를 UTF-8로 받기 위한 옵션.
# 이 옵션이 없으면 Windows 한국어 환경에서는 메시지가 MS949(CP949)로 나온다. encoding 실험에서 직접 본다.
# JDK 17은 sun.stdout.encoding, JDK 19부터는 stdout.encoding 이라는 이름을 쓴다. 둘 다 준다.
UTF8_OUT = ["-Dstdout.encoding=UTF-8", "-Dstderr.encoding=UTF-8",
            "-Dsun.stdout.encoding=UTF-8", "-Dsun.stderr.encoding=UTF-8"]

lines: list[str] = []


HOME = str(Path.home())


def out(text: str = "") -> None:
    # 공개 저장소에 올리는 결과 파일에 사용자 폴더 이름이 들어가지 않도록 ~ 로 바꾼다.
    text = text.replace(HOME, "~")
    print(text)
    lines.append(text)


# ---------------------------------------------------------------- JDK 찾기

def jdk_home(path: Path) -> Path | None:
    """JDK 폴더를 받아 bin/java 가 있는 홈을 돌려준다. macOS 묶음은 Contents/Home 아래에 있다."""
    for home in (path, path / "Contents" / "Home"):
        if (home / "bin" / f"java{EXE}").exists() and (home / "bin" / f"javac{EXE}").exists():
            return home
    return None


def feature_version(home: Path) -> int | None:
    """java -version 출력에서 주 버전(예: 25)을 읽는다."""
    proc = subprocess.run([str(home / "bin" / f"java{EXE}"), "-version"], capture_output=True)
    text = decode(proc.stderr)
    for token in text.split('"')[1:2]:
        head = token.split(".")[0]
        return int(head) if head.isdigit() else None
    return None


def find_jdk(feature: int, env_name: str, extra_globs: list[str]) -> Path | None:
    env = os.environ.get(env_name)
    candidates = [Path(env)] if env else []
    gradle_home = Path(os.environ.get("GRADLE_USER_HOME", Path.home() / ".gradle"))
    candidates += [Path(p) for p in sorted(glob.glob(str(gradle_home / "jdks" / f"*{feature}*")))]
    for pattern in extra_globs:
        candidates += [Path(p) for p in sorted(glob.glob(pattern))]
    for candidate in candidates:
        home = jdk_home(candidate) if candidate.is_dir() else None
        if home and feature_version(home) == feature:
            return home
        if env and candidate == Path(env):
            sys.exit(f"{env_name}={env} 는 JDK {feature}가 아니거나 javac가 없다.")
    return None


JDK25: Path
JDK17: Path | None


def tool(jdk: Path, name: str) -> str:
    return str(jdk / "bin" / f"{name}{EXE}")


def run(cmd: list[str], cwd: Path | None = None, raw: bool = False, env: dict | None = None):
    """명령을 실행하고 (종료 코드, 표준 출력, 표준 오류)를 돌려준다. raw=True면 바이트 그대로 돌려준다."""
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, env=env)
    if raw:
        return proc.returncode, proc.stdout, proc.stderr
    return proc.returncode, decode(proc.stdout), decode(proc.stderr)


def decode(data: bytes) -> str:
    """UTF-8로 읽어 보고, 안 되면 이 컴퓨터의 기본 인코딩(한국어 Windows는 MS949)으로 읽는다."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode(locale.getencoding(), errors="replace")


def expect_ok(label: str, result) -> tuple:
    """성공해야 하는 명령이 실패하면 결과를 적지 않고 멈춘다."""
    code, stdout, err = result
    if code != 0:
        raise RuntimeError(f"{label} 실패 (종료 코드 {code})\n{err if isinstance(err, str) else decode(err)}")
    return result


def first_lines(text: str, n: int = 3) -> str:
    return "\n".join("    " + line for line in text.strip().splitlines()[:n])


def javac(jdk: Path, args: list[str]):
    return run([tool(jdk, "javac"), "-J-Dstdout.encoding=UTF-8", "-J-Dstderr.encoding=UTF-8", *args])


def java(jdk: Path, args: list[str], cwd: Path | None = None):
    return run([tool(jdk, "java"), *UTF8_OUT, *args], cwd=cwd)


def major_version(class_dir: Path, name: str) -> str:
    _, stdout, _ = run([tool(JDK25, "javap"), "-v", "-cp", str(class_dir), name])
    for line in stdout.splitlines():
        if "major version" in line:
            return line.split(":")[1].strip()
    return "?"


# ---------------------------------------------------------------- 실험들

def exp_which_java() -> None:
    out("## 실험 1. 이 컴퓨터에서 'java'는 어느 것인가")
    out("PATH의 java, JAVA_HOME의 java, Gradle이 컴파일에 쓰는 java가 같은지 본다.")
    path_java = shutil.which("java")
    code, _, err = run(["java", "-version"]) if path_java else (None, "", "")
    out(f"- PATH의 java: {path_java}")
    out(first_lines(err, 1))
    java_home = os.environ.get("JAVA_HOME")
    out(f"- JAVA_HOME: {java_home}")
    if java_home and Path(java_home, "bin", f"java{EXE}").exists():
        _, _, err = run([str(Path(java_home, "bin", f"java{EXE}")), "-version"])
        out(first_lines(err, 1))
    out(f"- 이 실험 스크립트가 쓰는 JDK 25: {JDK25}")
    _, _, err = run([tool(JDK25, "java"), "-version"])
    out(first_lines(err, 1))
    gradlew = LAB / ("gradlew.bat" if IS_WINDOWS else "gradlew")
    code, stdout, _ = expect_ok("gradlew --version", run([str(gradlew), "--version", "-q"], cwd=LAB))
    for line in stdout.splitlines():
        if line.startswith(("Launcher JVM", "Daemon JVM")):
            out(f"- gradlew --version: {line.strip()}")
    # Gradle이 실제로 고른 JDK: 컴파일한 class 파일의 대상 버전과, run 작업이 띄운 JVM의 버전을 본다.
    expect_ok("gradle compileJava", run([str(gradlew), "-q", ":s01_setup:compileJava"], cwd=LAB))
    classes = HERE / "build" / "classes" / "java" / "main"
    out(f"- Gradle이 컴파일한 library/App.class 의 대상 버전 번호: {major_version(classes, 'library.App')}")
    code, stdout, _ = expect_ok("gradle run", run([str(gradlew), "-q", ":s01_setup:run"], cwd=LAB, raw=True))
    last = stdout.rstrip().splitlines()[-1] if stdout.strip() else b""
    out(f"- gradlew :s01_setup:run 마지막 줄의 \"Java N\" 부분: {last[:7].decode('ascii', 'replace')}")
    out()


def exp_version() -> None:
    out("## 실험 2. 컴파일한 JDK와 실행하는 JDK의 버전이 다르면")
    hello = PLAIN / "hello" / "Hello.java"
    d25 = WORK / "hello25"
    d17 = WORK / "hello-release17"
    code, _, err = javac(JDK25, ["-d", str(d25), str(hello)])
    out(f"- JDK 25 javac로 컴파일: 종료 코드 {code}, class 파일 major version {major_version(d25, 'Hello')}")
    code, _, err = javac(JDK25, ["--release", "17", "-d", str(d17), str(hello)])
    out(f"- JDK 25 javac --release 17로 컴파일: 종료 코드 {code}, major version {major_version(d17, 'Hello')}")
    code, stdout, _ = expect_ok("JDK 25 실행", java(JDK25, ["-cp", str(d25), "Hello"]))
    out(f"- JDK 25로 컴파일 → JDK 25로 실행: 종료 코드 {code}, 출력 {stdout.strip()!r}")
    if JDK17 is None:
        out("- JDK 17이 없어 옛 JDK 실행은 건너뜀")
        out()
        return
    code, stdout, err = java(JDK17, ["-cp", str(d25), "Hello"])
    out(f"- JDK 25로 컴파일 → JDK 17로 실행: 종료 코드 {code}")
    out(first_lines(err, 2))
    code, stdout, _ = expect_ok("--release 17을 JDK 17로 실행", java(JDK17, ["-cp", str(d17), "Hello"]))
    out(f"- --release 17로 컴파일 → JDK 17로 실행: 종료 코드 {code}, 출력 {stdout.strip()!r}")
    out()


def exp_compact() -> None:
    out("## 실험 3. 컴파일 없이 소스 파일 바로 실행, Java 25의 짧은 main")
    hello = PLAIN / "hello" / "Hello.java"
    compact = PLAIN / "compact" / "HelloCompact.java"
    code, stdout, _ = java(JDK25, [str(hello)])
    out(f"- JDK 25: java Hello.java → 종료 코드 {code}, 출력 {stdout.strip()!r}")
    code, stdout, err = java(JDK25, [str(compact)])
    out(f"- JDK 25: java HelloCompact.java (클래스 선언 없는 main) → 종료 코드 {code}, 출력 {stdout.strip()!r}")
    listing = sorted(p.name for p in (PLAIN / "compact").iterdir())
    out(f"- 실행 뒤 compact 폴더의 파일: {listing} (.class 파일이 생기지 않음)")
    if JDK17 is not None:
        code, stdout, err = java(JDK17, [str(compact)])
        out(f"- JDK 17: java HelloCompact.java → 종료 코드 {code}")
        out(first_lines(err, 2))
    out()


def exp_typebug() -> None:
    out("## 실험 4. 같은 실수를 Java와 Python은 언제 알려 주는가")
    out("연체 일수를 글자로 받아 100을 곱하는 실수. 실수는 연체가 있을 때만 지나가는 줄에 있다.")
    code, _, err = javac(JDK25, ["-d", str(WORK / "typebug"), str(PLAIN / "typebug" / "RentalFee.java")])
    out(f"- javac RentalFee.java: 종료 코드 {code} (class 파일 생성 여부: {(WORK / 'typebug' / 'RentalFee.class').exists()})")
    out(first_lines(err, 5))
    code, stdout, err = run([sys.executable, str(PLAIN / "typebug" / "rental_fee.py")])
    out(f"- python rental_fee.py: 종료 코드 {code}")
    out(first_lines(stdout, 2))
    out()


def exp_package() -> None:
    out("## 실험 5. 패키지와 클래스 경로")
    d = WORK / "pkg"
    code, _, err = javac(JDK25, ["-d", str(d), str(PLAIN / "pkg" / "src" / "library" / "App.java")])
    produced = sorted(str(p.relative_to(d)).replace("\\", "/") for p in d.rglob("*.class"))
    out(f"- javac -d out/pkg App.java → 만든 파일: {produced}")
    cases = [
        ("-cp pkg App (패키지 이름 없이)", ["-cp", str(d), "App"], None),
        ("-cp pkg library.App (패키지 이름까지)", ["-cp", str(d), "library.App"], None),
        ("library 폴더 안에서 -cp . App", ["-cp", ".", "App"], d / "library"),
    ]
    for label, args, cwd in cases:
        code, stdout, err = java(JDK25, args, cwd=cwd)
        out(f"- java {label}: 종료 코드 {code}")
        out(first_lines(stdout or err, 2))
    out()


def timed_runs(cmd: list[str], runs: int, cwd: Path | None = None) -> list[float]:
    times = []
    for _ in range(runs):
        start = time.perf_counter()
        proc = subprocess.run(cmd, cwd=cwd, capture_output=True)
        elapsed = (time.perf_counter() - start) * 1000
        if proc.returncode != 0:
            raise RuntimeError(f"실패: {cmd}\n{decode(proc.stderr)}")
        times.append(elapsed)
    return times


def exp_startup(runs: int) -> None:
    out(f"## 실험 6. 'hello' 한 줄 출력 프로그램의 시작부터 끝까지 걸린 시간 (방법마다 예비 1번 뒤 {runs}번)")
    out("프로세스를 만들고 끝날 때까지의 벽시계 시간. 디스크 캐시를 데우려고 방법마다 1번 먼저 실행하고, 그 결과는 통계에 넣지 않는다.")
    d25 = WORK / "hello25"
    javac(JDK25, ["-d", str(d25), str(PLAIN / "hello" / "Hello.java")])
    cases = [
        ("python hello.py", [sys.executable, str(PLAIN / "hello" / "hello.py")]),
        ("java -cp . Hello (미리 컴파일)", [tool(JDK25, "java"), "-cp", str(d25), "Hello"]),
        ("java -Xshare:off -cp . Hello (클래스 공유 끔)", [tool(JDK25, "java"), "-Xshare:off", "-cp", str(d25), "Hello"]),
        ("java Hello.java (소스 바로 실행)", [tool(JDK25, "java"), str(PLAIN / "hello" / "Hello.java")]),
    ]
    out()
    out("| 실행 방법 | 중앙값(ms) | 최솟값(ms) | 최댓값(ms) |")
    out("|---|---|---|---|")
    for label, cmd in cases:
        timed_runs(cmd, 1)
        times = timed_runs(cmd, runs)
        out(f"| {label} | {statistics.median(times):.0f} | {min(times):.0f} | {max(times):.0f} |")
    out()


def exp_warmup() -> None:
    out("## 실험 7. 같은 계산을 되풀이할 때 회차별 시간 (2 이상 한도 미만의 소수 세기)")
    out("작은 계산(한도 5,000)과 큰 계산(한도 200,000)을 각각 잰다.")
    d = WORK / "warmup"
    javac(JDK25, ["-d", str(d), str(PLAIN / "warmup" / "Warmup.java")])
    for limit in ("5000", "200000"):
        out(f"- 한도 {int(limit):,}")
        cases = [
            ("JDK 25 기본(JIT 켬)", [tool(JDK25, "java"), "-cp", str(d), "Warmup", "10", limit]),
            ("JDK 25 -Xint(해석만, JIT 끔)", [tool(JDK25, "java"), "-Xint", "-cp", str(d), "Warmup", "3", limit]),
            ("Python", [sys.executable, str(PLAIN / "warmup" / "warmup.py"), "3", limit]),
        ]
        for label, cmd in cases:
            code, stdout, err = expect_ok(label, run(cmd))
            rounds = [line.split(":")[1].split("us")[0].strip() for line in stdout.splitlines() if line.startswith("round")]
            out(f"    {label}: 회차별 마이크로초 = {', '.join(rounds)}")
    out()


def exp_encoding() -> None:
    out("## 실험 8. 한글이 깨지는 곳: 소스 파일 읽기와 표준 출력")
    out("\"도서\"를 UTF-8로 쓰면 EB 8F 84 EC 84 9C, MS949(CP949)로 쓰면 B5 B5 BC AD 바이트가 된다.")
    src = PLAIN / "encoding" / "Encodings.java"
    d25 = WORK / "enc25"
    javac(JDK25, ["-d", str(d25), str(src)])

    def show(label: str, cmd: list[str]) -> None:
        code, stdout, _ = expect_ok(label, run(cmd, raw=True))
        text_lines = stdout.split(b"\n")
        props = [line.decode("ascii", "replace").strip() for line in text_lines if b"=" in line]
        word = [line.rstrip(b"\r") for line in text_lines if line and b"=" not in line]
        word_hex = word[0].hex(" ").upper() if word else "(없음)"
        kind = {"EB 8F 84 EC 84 9C": "UTF-8", "B5 B5 BC AD": "MS949"}.get(word_hex, "깨짐")
        out(f"- {label}")
        out(f"    {', '.join(props)}")
        out(f"    \"도서\" 줄의 바이트: {word_hex} → {kind}")

    show("JDK 25 컴파일, JDK 25 실행, 옵션 없음", [tool(JDK25, "java"), "-cp", str(d25), "Encodings"])
    show("JDK 25 컴파일, JDK 25 실행, -Dstdout.encoding=UTF-8",
         [tool(JDK25, "java"), "-Dstdout.encoding=UTF-8", "-cp", str(d25), "Encodings"])
    if JDK17 is not None:
        d17 = WORK / "enc17"
        d17u = WORK / "enc17-utf8"
        code, _, err = run([tool(JDK17, "javac"), "-J-Dsun.stderr.encoding=UTF-8", "-d", str(d17), str(src)])
        out(f"- JDK 17 javac(옵션 없음)로 컴파일: 종료 코드 {code}, 오류 출력 {len(err.splitlines())}줄. 처음 두 줄:")
        out(first_lines(err, 2))
        if code == 0:
            show("JDK 17 javac(옵션 없음) 컴파일, JDK 17 실행, -Dsun.stdout.encoding=UTF-8",
                 [tool(JDK17, "java"), "-Dsun.stdout.encoding=UTF-8", "-cp", str(d17), "Encodings"])
        expect_ok("JDK 17 javac -encoding UTF-8", run([tool(JDK17, "javac"), "-encoding", "UTF-8", "-d", str(d17u), str(src)]))
        show("JDK 17 javac -encoding UTF-8 컴파일, JDK 17 실행, -Dsun.stdout.encoding=UTF-8",
             [tool(JDK17, "java"), "-Dsun.stdout.encoding=UTF-8", "-cp", str(d17u), "Encodings"])
    out()


def gradle(args: list[str]) -> tuple[float, str]:
    gradlew = LAB / ("gradlew.bat" if IS_WINDOWS else "gradlew")
    start = time.perf_counter()
    proc = subprocess.run([str(gradlew), "--console=plain", *args], cwd=LAB, capture_output=True)
    elapsed = time.perf_counter() - start
    if proc.returncode != 0:
        raise RuntimeError(decode(proc.stdout)[-2000:] + "\n" + decode(proc.stderr)[-2000:])
    return elapsed, decode(proc.stdout)


def task_states(log: str) -> str:
    """Gradle 출력에서 s01_setup 작업마다 실행했는지, 건너뛰었는지(UP-TO-DATE 등)를 센다."""
    tasks = [line for line in log.splitlines() if line.startswith("> Task :s01_setup:")]
    skipped = [t for t in tasks if t.rstrip().endswith(("UP-TO-DATE", "NO-SOURCE", "FROM-CACHE", "SKIPPED"))]
    return f"작업 {len(tasks)}개 중 건너뜀 {len(skipped)}개"


def test_counts() -> str:
    """Gradle이 남긴 시험 결과 파일(XML)에서 시험 수와 실패 수를 센다."""
    import xml.etree.ElementTree as ET
    total = failed = 0
    for xml in (HERE / "build" / "test-results" / "test").glob("*.xml"):
        root = ET.parse(xml).getroot()
        total += int(root.get("tests", 0))
        failed += int(root.get("failures", 0)) + int(root.get("errors", 0))
    return f"시험 {total}개, 실패 {failed}개"


def exp_gradle(runs: int) -> None:
    out(f"## 실험 9. Gradle 빌드 시간 ({runs}번씩, 초)")
    out("빌드 = 컴파일 + 시험 + jar 만들기. Gradle 배포판과 JDK는 이미 내려받은 상태에서 잰다.")
    cold, warm_clean, up_to_date = [], [], []
    states = {}
    for _ in range(runs):
        gradle(["--stop"])
        t, log = gradle([":s01_setup:clean", ":s01_setup:build"])
        cold.append(t)
        states["cold"] = task_states(log)
        t, log = gradle([":s01_setup:clean", ":s01_setup:build"])
        warm_clean.append(t)
        states["warm"] = task_states(log)
        tests = test_counts()
        t, log = gradle([":s01_setup:build"])
        up_to_date.append(t)
        states["same"] = task_states(log)
    out()
    out("| 상황 | 중앙값 | 최솟값 | 최댓값 |")
    out("|---|---|---|---|")
    for label, values, key in [
        ("데몬 없이 처음부터 빌드(clean build)", cold, "cold"),
        ("데몬이 떠 있을 때 처음부터 빌드(clean build)", warm_clean, "warm"),
        ("바뀐 것이 없을 때 다시 빌드(build)", up_to_date, "same"),
    ]:
        out(f"| {label} | {statistics.median(values):.1f} | {min(values):.1f} | {max(values):.1f} |")
    out()
    out("마지막 회차의 작업 상태(Gradle 출력의 > Task 줄):")
    out(f"- 데몬 없이 처음부터: {states['cold']}")
    out(f"- 데몬이 떠 있을 때 처음부터: {states['warm']}")
    out(f"- 바뀐 것이 없을 때: {states['same']}")
    out(f"- 마지막 clean build의 시험 결과: {tests}")
    jar = HERE / "build" / "libs" / "s01_setup.jar"
    code, stdout, _ = expect_ok("java -jar", java(JDK25, ["-jar", str(jar), "Java"]))
    out()
    out(f"- java -jar build/libs/s01_setup.jar Java → 종료 코드 {code}")
    out(first_lines(stdout, 2))
    out()


EXPERIMENTS = {
    "which": exp_which_java,
    "version": exp_version,
    "compact": exp_compact,
    "typebug": exp_typebug,
    "package": exp_package,
    "startup": lambda: exp_startup(15),
    "warmup": exp_warmup,
    "encoding": exp_encoding,
    "gradle": lambda: exp_gradle(3),
}


def main() -> int:
    # 결과에 한글이 들어가므로 콘솔 인코딩과 상관없이 UTF-8로 출력한다.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("names", nargs="*", help=f"고를 실험: {', '.join(EXPERIMENTS)}")
    parser.add_argument("--out", help="결과를 이 파일에도 쓴다")
    args = parser.parse_args()
    names = args.names or list(EXPERIMENTS)
    unknown = [n for n in names if n not in EXPERIMENTS]
    if unknown:
        parser.error(f"모르는 실험: {unknown}")

    global JDK25, JDK17
    found = find_jdk(25, "JDK25_HOME", [])
    if found is None:
        sys.exit("JDK 25를 찾지 못했다. lab 폴더에서 ./gradlew -q javaToolchains 로 JDK 25 위치를 보고 JDK25_HOME에 넣는다.")
    JDK25 = found
    JDK17 = find_jdk(17, "JDK17_HOME", [r"C:\Program Files\Eclipse Adoptium\jdk-17*",
                                         "/usr/lib/jvm/*17*", "/Library/Java/JavaVirtualMachines/*17*"])

    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)

    out("# 1단계 실험 결과")
    out(f"- 운영체제: {sys.platform}, Python {sys.version.split()[0]}")
    out(f"- JDK 25: {JDK25}")
    out(f"- JDK 17: {JDK17 or '없음'}")
    out()
    for name in names:
        EXPERIMENTS[name]()

    if args.out:
        Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
