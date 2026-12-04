# 1. 개발 환경과 첫 프로그램

1부(Java 핵심)의 첫 단계다. Python은 `python app.py` 한 줄로 실행되지만, Java는 컴파일, 실행, 빌드 도구가 각각 따로 있다. 이 단계에서는 그 단계들을 하나씩 손으로 해 보고, 각 단계에서 무엇이 잘못될 수 있는지 직접 겪어 본다. 앞으로 Spring을 배우다 "클래스를 찾을 수 없다"나 "버전이 맞지 않는다" 같은 오류를 만났을 때, 그것이 코드 문제가 아니라 환경 문제라는 것을 바로 알아보는 것이 목표다.

## 이 단계가 답하는 질문

- Q1. 내가 쓴 Java 코드가 실행되기까지 어떤 단계를 거치고, 각 단계에서 어떤 종류의 실수를 잡아 주는가?
- Q2. 이 컴퓨터에서 "java"라고 치면 어느 Java가 실행되고, 빌드 도구는 어느 Java로 컴파일하는가? 둘이 다르면 무슨 일이 생기는가?
- Q3. 패키지 이름, 폴더 구조, 클래스 경로는 서로 어떤 관계이고, "클래스를 찾을 수 없다" 오류는 어떻게 읽는가?

## 한 줄 답 (직접 쓰기)

> *(아래 실험과 해석을 읽은 뒤, 세 질문에 대한 답을 내 말로 한두 문장씩 쓴다. 다 쓴 뒤 맨 아래 "참고 답"과 비교한다.)*

## 예제 서비스에 들어온 요구사항

- 요구사항: 책 목록을 콘솔에 출력한다. 인자로 글자를 주면 제목에 그 글자가 들어간 책만 출력한다.
- 지금 코드에서 불편한 점: 아직 코드가 없다. 다만 Java 프로그램이 어떤 과정을 거쳐 실행되는지 모르고 Spring부터 쓰면, 오류가 났을 때 코드 문제인지 환경 문제인지 구분하지 못한다. 그래서 같은 프로그램을 도구 없이 한 번, 빌드 도구로 한 번 실행해 본다.

## 개념 정리

### Java 프로그램이 실행되기까지

Python과 가장 크게 다른 점은 "컴파일"이라는 단계가 따로 있다는 것이다.

```
Hello.java  ──javac(컴파일러)──▶  Hello.class  ──java(JVM)──▶  실행
  소스 코드                         바이트코드
  (사람이 읽는 글자)                (JVM이 읽는 명령어 묶음)
```

| 용어 | 뜻 | Python에서 비슷한 것 |
|---|---|---|
| 소스 파일(`.java`) | 사람이 쓴 코드. 파일 하나에 `public` 클래스 하나를 두고, 파일 이름과 클래스 이름이 같아야 한다 | `.py` 파일 |
| 컴파일러(`javac`) | 소스 파일을 읽고 문법과 타입을 검사한 뒤 바이트코드로 바꾼다. 검사에서 실수를 찾으면 class 파일을 만들지 않는다 | 없음. Python도 내부에서 바이트코드(`.pyc`)를 만들지만 타입 검사는 하지 않는다 |
| 바이트코드, class 파일(`.class`) | 특정 운영체제나 CPU에 묶이지 않은 명령어 묶음. 같은 class 파일을 Windows, Linux, macOS의 JVM이 모두 실행한다 | `__pycache__`의 `.pyc` |
| JVM(Java 가상 머신, `java`) | class 파일을 읽어 실행하는 프로그램. 이 저장소가 쓰는 HotSpot JVM은 처음에는 바이트코드를 해석해 실행하다가, 자주 실행되는 부분을 기계어로 바꿔(JIT 컴파일) 빠르게 실행한다. 이 방식은 HotSpot의 구현이고, JVM 명세가 요구하는 것은 아니다 | `python` 인터프리터. 다만 CPython 3.14는 JIT이 기본으로 꺼져 있다 |
| JDK | 컴파일러, JVM, 각종 도구(`javap`, `jshell`, `jar`)를 모두 담은 개발용 묶음 | Python 설치본 전체 |
| JRE | 실행에 필요한 JVM과 기본 라이브러리만 담은 묶음. 지금은 별도로 배포하지 않는 곳이 많고, 서버 Docker 이미지에서 "JRE 이미지"라는 이름으로 남아 있다 | 없음 |

`javap -c`로 class 파일 안을 열어 보면 바이트코드가 보인다. `Hello`의 `main`은 아래 네 줄의 명령이 된다.

```
public static void main(java.lang.String[]);
  Code:
     0: getstatic     #7    // Field java/lang/System.out:Ljava/io/PrintStream;
     3: ldc           #13   // String hello
     5: invokevirtual #15   // Method java/io/PrintStream.println:(Ljava/lang/String;)V
     8: return
```

`System.out`을 가져오고(getstatic), 글자 `"hello"`를 올리고(ldc), `println`을 부르고(invokevirtual), 끝낸다(return). 코드에 쓰지 않은 생성자 `Hello()`도 class 파일에는 들어 있었다. 생성자를 하나도 쓰지 않으면 컴파일러가 빈 생성자를 넣는다. (근거: 직접 확인(실행), 문서: Java 언어 명세 8.8.9절 기본 생성자)

### class 파일에는 버전 번호가 있다

class 파일 맨 앞에는 "이 파일이 대상으로 하는 Java 버전"이 숫자로 적혀 있다. 컴파일러가 정해서 적는데, 기본값은 컴파일러 자신의 버전이다. JVM은 자기보다 새 버전 번호가 적힌 class 파일을 실행하지 않는다.

| Java 버전 | class 파일 버전 번호(major version) |
|---|---|
| 17 | 61 |
| 21 | 65 |
| 25 | 69 |

(근거: 문서: Java 가상 머신 명세 4.1절. 17과 25는 실험 2에서 직접 확인)

그래서 "어느 Java로 컴파일하는가"와 "어느 Java로 실행하는가"를 함께 맞춰야 한다. Python은 같은 `.py` 파일을 3.12와 3.14에서 모두 실행할 수 있는 경우가 많지만(새 문법을 쓰지 않았다면), Java는 문법이 같아도 버전 번호 때문에 옛 JVM에서 실행이 거부된다.

`javac --release 17`처럼 옵션을 주면, 같은 JDK 25 컴파일러가 대상 버전을 17(번호 61)로 적고, 17에 없는 문법과 라이브러리를 쓰면 오류를 낸다. 그래서 번호는 "만든 컴파일러"가 아니라 "대상 버전"을 뜻한다.

### 같은 컴퓨터에 Java가 여러 개 있을 수 있다

Java는 설치 프로그램 하나로 끝나지 않는 경우가 많다. 다른 프로젝트(이 컴퓨터에서는 Spark 실습)가 자기 Java를 설치하고, IDE가 또 다른 Java를 내려받는다. 어느 Java가 쓰이는지는 아래 세 곳이 정한다.

| 정하는 곳 | 누가 보는가 |
|---|---|
| PATH | 명령 창에서 `java`, `javac`를 쳤을 때 |
| JAVA_HOME 환경 변수 | Gradle과 Maven의 실행 스크립트, 많은 서버 도구. JAVA_HOME이 있으면 PATH보다 먼저 본다 |
| 빌드 파일의 툴체인 설정 | Gradle이 컴파일, 시험, 실행에 쓸 JDK. 이 설정이 있으면 위 두 곳과 상관없이 정한 버전을 쓰고, 없으면 내려받는다 |

### 빌드 도구: Gradle과 Gradle Wrapper

파일이 몇 개뿐이면 `javac`로 충분하다. 하지만 실제 프로젝트에서는 아래 일을 매번 손으로 할 수 없다.

- 외부 라이브러리(Spring, JUnit)를 내려받아 클래스 경로에 넣기
- 바뀐 파일만 다시 컴파일하기
- 시험 돌리기, jar 만들기

이 일을 하는 것이 빌드 도구다. Java에서는 Maven과 Gradle을 주로 쓴다. Python에서 `pip`, `pyproject.toml`, `pytest` 실행을 합친 것과 비슷하다.

| 파일 | 하는 일 |
|---|---|
| `settings.gradle.kts` | 프로젝트 이름과 하위 프로젝트 목록. 이 저장소는 단계마다 하위 프로젝트 하나를 둔다 |
| `build.gradle.kts` | 플러그인, 의존 라이브러리, Java 버전, 시험 설정. `.kts`는 Kotlin 문법으로 쓴다는 뜻이다 |
| `gradlew`, `gradlew.bat` | Gradle Wrapper 실행 파일. 컴퓨터에 Gradle이 없어도 정해진 버전을 내려받아 실행한다 |
| `gradle/wrapper/gradle-wrapper.properties` | 내려받을 Gradle 버전과 주소, 내려받은 파일의 확인값(SHA-256) |
| `gradle/wrapper/gradle-wrapper.jar` | Wrapper 자체. 저장소에 함께 넣는다. 이 파일이 바뀌면 누가 무엇으로 바꿨는지 확인해야 한다 |
| `gradle/gradle-daemon-jvm.properties` | Gradle 데몬(뒤에서 설명)을 어느 Java 버전으로 띄울지 |

Gradle은 처음 실행할 때 "데몬"이라는 프로세스를 하나 띄우고, 다음 빌드부터 그 프로세스를 다시 쓴다. JVM은 시작하고 데워지는 데 시간이 걸리기 때문이다(실험 6, 7, 9에서 확인).

### 패키지와 클래스 경로

Java의 패키지는 Python의 패키지(폴더)와 비슷하지만 규칙이 더 엄격하다.

- 소스 맨 위에 `package library;`라고 쓰면 그 클래스의 진짜 이름은 `App`이 아니라 `library.App`이 된다.
- `javac -d out`으로 컴파일하면 class 파일은 소스 파일이 어디 있든 `out/library/App.class` 경로에 놓인다. 소스 파일을 다른 폴더에 둬도 파일 경로를 직접 넘기면 컴파일은 된다. 하지만 빌드 도구와 컴파일러의 소스 찾기 기능은 소스 폴더도 패키지 경로와 같다고 보고 찾으므로, 소스도 같은 경로에 두는 것이 관례다.
- JVM은 클래스 경로(`-cp`)로 받은 폴더나 jar 안에서 `library/App.class`를 찾는다.

Python은 `import`할 때 현재 폴더와 `sys.path`를 차례로 찾는다. Java의 클래스 경로가 `sys.path`에 해당한다.

### 한글이 깨지는 두 곳

Windows 한국어 환경에서 Java를 쓰면 한글이 두 곳에서 깨질 수 있다.

1. **소스 파일을 읽을 때**: 컴파일러가 소스 파일을 어떤 인코딩으로 읽는가. Java 18부터는 기본값이 UTF-8이다(JEP 400). 17까지는 운영체제 기본값(한국어 Windows는 MS949)이었다.
2. **표준 출력에 쓸 때**: `System.out.println`이 글자를 어떤 바이트로 바꿔 내보내는가. Java 19부터 `stdout.encoding` 속성이 정하고, 콘솔에 붙어 있으면 콘솔의 코드 페이지(한국어 Windows는 MS949)를 따른다.

## Python과 비교

| 하는 일 | Python | Java | 다른 점 |
|---|---|---|---|
| 프로그램 실행 | `python hello.py` | `javac Hello.java` 다음 `java Hello`. 파일 하나면 `java Hello.java`도 된다 | Java는 실행 전에 타입 검사를 하는 컴파일 단계가 있다 |
| 버전 여러 개 관리 | `py -3.14`, 가상 환경, `uv` | PATH, JAVA_HOME, 빌드 도구의 툴체인 | Java는 컴파일한 버전보다 옛 JVM에서 실행이 거부된다 |
| 의존 라이브러리 | `pip install`, `pyproject.toml` | `build.gradle.kts`의 `dependencies`, Maven 중앙 저장소 | Java는 빌드 도구가 내려받아 클래스 경로에 넣는다. 가상 환경 같은 따로 만든 폴더가 없다 |
| 모듈 찾기 | `sys.path` | 클래스 경로(`-cp`) | Java는 class 파일이 패키지 이름과 같은 폴더 경로에 놓여야 찾는다 |
| 배포 단위 | 소스 그대로, wheel | jar(class 파일을 묶은 zip) | 시작 클래스 정보(`Main-Class`)와 필요한 라이브러리가 jar 안에 함께 있으면 jar 하나와 JVM으로 실행된다. Spring Boot는 라이브러리까지 묶은 jar를 만든다 |
| 시험 | `pytest` | JUnit, `./gradlew test` | 시험 파일 위치가 `src/test/java`로 정해져 있다 |
| 대화형 실행 | `python` | `jshell` | |

## 비교한 방식

### 방식 A: `javac`와 `java`를 직접 쓰기

- 파일: `lab/s01_setup/plain/` 아래 폴더별 예제
- 컴파일과 실행을 따로 한다. 무슨 일이 일어나는지 다 보이지만, 파일이 늘어나면 클래스 경로와 컴파일 순서를 직접 챙겨야 한다.

```
javac -d out/hello plain/hello/Hello.java     # out/hello/Hello.class 를 만든다
java -cp out/hello Hello                      # 클래스 경로에서 Hello 를 찾아 실행한다
```

이 명령을 그대로 치면 PATH에 있는 `javac`와 `java`가 쓰인다. 이 컴퓨터에서는 17이다(실험 1). 실험 스크립트는 JDK 25의 경로를 직접 붙여 실행한다.

### 방식 B: 소스 파일 바로 실행

- 파일: `lab/s01_setup/plain/hello/Hello.java`, `lab/s01_setup/plain/compact/HelloCompact.java`
- `java Hello.java`처럼 소스 파일을 주면 JVM이 메모리 안에서 컴파일하고 바로 실행한다(Java 11부터, JEP 330). class 파일을 남기지 않는다.
- Java 25부터는 클래스 선언 없이 `void main()`만 써도 된다(JEP 512). 짧은 스크립트나 연습용이다.

```java
// HelloCompact.java 전체
void main() {
    IO.println("hello");
}
```

### 방식 C: Gradle 프로젝트

- 파일: `lab/settings.gradle.kts`, `lab/build.gradle.kts`, `lab/s01_setup/build.gradle.kts`, `lab/s01_setup/src/`
- 소스는 `src/main/java`, 시험은 `src/test/java`에 둔다. 이 폴더 규칙은 Maven에서 시작해 Gradle도 따른다. Spring Boot 프로젝트도 같은 모양이다.

```
lab/
├── settings.gradle.kts          # 하위 프로젝트 목록, JDK 자동 내려받기 플러그인
├── build.gradle.kts             # 모든 단계 공통: Java 25 툴체인, UTF-8, JUnit
├── gradlew, gradlew.bat, gradle/
└── s01_setup/
    ├── build.gradle.kts         # 이 단계: application 플러그인, JUnit 의존성, jar 실행 정보
    ├── src/main/java/library/   # Book(책 한 권), BookCatalog(목록과 검색), App(시작점)
    ├── src/test/java/library/   # BookCatalogTest(시험 5개)
    ├── plain/                   # 방식 A, B와 실험용 예제(Gradle이 컴파일하지 않음)
    ├── experiment.py            # 실험 1–9
    └── results.txt              # 실험 원본 출력
```

툴체인 설정은 아래 몇 줄이다. 컴퓨터에 맞는 JDK가 없으면 Gradle이 내려받는다.

```kotlin
// lab/build.gradle.kts
extensions.configure<JavaPluginExtension> {
    toolchain {
        languageVersion = JavaLanguageVersion.of(25)   // 주 버전
        vendor = JvmVendorSpec.ADOPTIUM                // 배포판(Eclipse Temurin)
    }
}
```

예제 코드의 핵심은 아래와 같다. 문법은 2–7단계에서 자세히 다루고, 여기서는 "Python과 대충 무엇이 대응되는지"만 본다.

```java
// BookCatalog.java 의 일부
public class BookCatalog {
    private final List<Book> books;              // 필드 선언. 타입을 반드시 적는다

    public BookCatalog(List<Book> books) {       // 생성자. Python의 __init__
        this.books = List.copyOf(books);         // 바깥 목록이 바뀌어도 영향받지 않게 복사본을 둔다
    }

    public List<Book> searchByTitle(String keyword) {
        String lower = keyword.toLowerCase();
        return books.stream()                    // Python의 [b for b in books if ...] 와 비슷하다
                .filter(book -> book.title().toLowerCase().contains(lower))
                .toList();
    }
}
```

## 실험 전 내 예상 (직접 쓰기)

아래 실험 결과를 보기 전에 예상을 적는다. 틀려도 된다. 틀린 곳이 이 단계에서 배울 곳이다.

| 실험 | 내 예상 | 맞았나 |
|---|---|---|
| 1. PATH의 java, JAVA_HOME의 java, Gradle이 쓰는 java는 같은 버전인가 | | |
| 2. Java 25로 컴파일한 class 파일을 Java 17로 실행하면 | | |
| 3. 클래스 선언 없는 `void main()` 파일을 Java 17로 실행하면 | | |
| 4. 글자에 숫자를 곱하는 실수를 Java와 Python은 각각 언제 알려 주는가 | | |
| 5. `package library;` 클래스를 `java -cp out App`으로 실행하면 | | |
| 6. 'hello' 출력 프로그램의 시작 시간: Python과 Java 중 어느 쪽이 빠른가, 몇 배인가 | | |
| 7. 같은 계산을 10번 되풀이하면 Java의 회차별 시간은 어떻게 바뀌는가. Python보다 몇 배 빠른가 | | |
| 8. Windows 한국어 환경에서 Java 25가 "도서"를 표준 출력으로 내보내면 UTF-8인가 | | |
| 9. 바뀐 것이 없을 때 Gradle 빌드는 몇 초 걸리는가 | | |

## 실험

- 환경: Windows 11 Pro, Eclipse Temurin JDK 25.0.5.1과 17.0.20.1, Python 3.14.6, Gradle 9.9.3, JUnit 6.1.3. 빌드 파일은 Java 25와 Temurin 배포판까지 고정하고, 패치 버전은 고정하지 않는다
- 방법: 실험 스크립트가 JDK의 `javac`, `java`, `javap`와 Gradle Wrapper를 차례로 실행하고 결과를 기록한다. JVM 메시지는 UTF-8로 받도록 옵션을 줬다(실험 8은 이 옵션을 일부러 빼고 비교했다). 성공해야 할 명령이 실패하면 스크립트가 멈추므로, 결과 파일에 적힌 실패는 모두 일부러 만든 실패다. gradle 실험은 시작할 때 `./gradlew --stop`으로 같은 Gradle 버전의 데몬을 모두 멈추므로, 같은 버전으로 다른 빌드를 돌리는 중이면 `python experiment.py which version compact typebug package startup warmup encoding`처럼 gradle을 빼고 돌린다.
- 실행한 명령 (`java-spring/lab/s01_setup` 폴더에서):

```
python experiment.py --out results.txt
```

- 원본 출력: `lab/s01_setup/results.txt`. 표의 수치는 모두 이 파일의 값이다. 스크립트를 고치면서 같은 실험을 네 번 돌렸는데, 앞의 세 번은 원본 출력을 남기지 않았다. 그 값을 인용한 곳에는 "앞선 회차(원본 없음)"라고 적었다.
- 시간 측정의 한계: 다른 Docker 컨테이너 여러 개가 돌고 있는 컴퓨터에서 쟀다. 그래서 같은 측정도 회차마다 흔들렸다(예: 미리 컴파일한 Java의 시작 시간 중앙값이 회차에 따라 51–70ms). 몇 배 차이인지와 순서를 결론으로 삼는다.

### 실험 1. 이 컴퓨터에서 "java"는 어느 것인가

| 어디서 찾은 java | 버전 |
|---|---|
| PATH의 `java` | 17.0.20.1 (Temurin) |
| JAVA_HOME | 21.0.12.1 (다른 프로젝트가 설치한 Temurin) |
| Gradle 툴체인(빌드 파일에 25로 적음) | 25.0.5.1 (Gradle이 사용자 폴더의 `.gradle/jdks`에 내려받음) |
| `gradlew --version`의 Launcher JVM(Gradle 실행 스크립트가 띄운 Java) | 21.0.12.1. JAVA_HOME을 따라갔다 |
| `gradlew --version`의 Daemon JVM | "Java 25, Eclipse Temurin과 호환" (`gradle/gradle-daemon-jvm.properties`에 적음) |
| Gradle이 컴파일한 `library/App.class`의 대상 버전 번호 | 69 (Java 25) |
| `./gradlew :s01_setup:run`이 띄운 프로그램이 알려 준 Java 버전 | 25 |

JAVA_HOME은 Windows 사용자 환경 변수(21)와 시스템 환경 변수(17)에 각각 있었고, 프로그램에 보이는 값은 사용자 쪽(21)이었다. PowerShell에서 `[Environment]::GetEnvironmentVariable("JAVA_HOME","User")`와 `"Machine"`으로 따로 조회해 확인했다(실험 스크립트 밖에서 한 번 확인한 것이라 원본 출력은 없다).

### 실험 2. 컴파일한 JDK와 실행하는 JDK의 버전이 다르면

| 컴파일 | 실행 | 결과 |
|---|---|---|
| JDK 25 `javac` (버전 번호 69) | JDK 25 | 성공 |
| JDK 25 `javac` (버전 번호 69) | JDK 17 | 실패, 종료 코드 1. `UnsupportedClassVersionError: Hello has been compiled by a more recent version of the Java Runtime (class file version 69.0), this version of the Java Runtime only recognizes class file versions up to 61.0` |
| JDK 25 `javac --release 17` (버전 번호 61) | JDK 17 | 성공 |

### 실험 3. 소스 파일 바로 실행과 Java 25의 짧은 main

| 실행 | 결과 |
|---|---|
| JDK 25: `java Hello.java` | 성공. `hello` 출력 |
| JDK 25: `java HelloCompact.java` (클래스 선언 없는 `void main()`) | 성공. 실행 뒤 폴더에 `.class` 파일이 생기지 않았다 |
| JDK 17: `java HelloCompact.java` | 실패. `error: class, interface, enum, or record expected` |

### 실험 4. 같은 실수를 Java와 Python은 언제 알려 주는가

연체 일수를 글자(`"3"`)로 받아 100을 곱하는 실수를 두 언어에 똑같이 넣었다. 실수는 연체가 있을 때만 지나가는 줄에 있다.

```java
static int fee(boolean overdue, String overdueDays) {
    if (!overdue) { return 0; }
    return overdueDays * 100;   // 실수
}
```

| 언어 | 언제 알려 줬나 | 결과 |
|---|---|---|
| Java | 컴파일할 때 | `javac` 종료 코드 1, class 파일 만들지 않음. `error: bad operand types for binary operator '*'`, `first type: String`, `second type: int` |
| Python | 알려 주지 않음 | 종료 코드 0. 연체가 없는 경우는 `0`, 연체가 있는 경우는 `"333…"`(글자 `3`이 100개인 문자열)을 돌려줬다. Python에서 글자 곱하기 정수는 "글자 되풀이"라서 오류가 아니다 |

### 실험 5. 패키지와 클래스 경로

`package library;`를 쓴 `App.java`를 `javac -d out/pkg`로 컴파일하면 `out/pkg/library/App.class`가 생겼다.

| 실행 | 결과 |
|---|---|
| `java -cp out/pkg App` (패키지 이름 없이) | 실패. `ClassNotFoundException: App` |
| `java -cp out/pkg library.App` (패키지 이름까지) | 성공 |
| `out/pkg/library` 폴더 안에서 `java -cp . App` | 실패. `NoClassDefFoundError: App (wrong name: library/App)` |

### 실험 6. 'hello' 한 줄 출력 프로그램의 시작부터 끝까지 걸린 시간

프로세스를 만들고 끝날 때까지의 시간을 쟀다. 방법마다 디스크 캐시를 데우려고 1번 먼저 실행해 버리고, 그다음 15번을 통계에 넣었다.

| 실행 방법 | 중앙값(ms) | 최솟값(ms) | 최댓값(ms) |
|---|---|---|---|
| `python hello.py` | 44 | 37 | 51 |
| `java -cp . Hello` (미리 컴파일, JDK 25) | 70 | 55 | 112 |
| `java -Xshare:off -cp . Hello` (클래스 공유 끔) | 73 | 69 | 81 |
| `java Hello.java` (소스 바로 실행) | 476 | 386 | 634 |

앞선 회차(원본 없음)의 중앙값은 Python 41, 43, 52ms, 미리 컴파일한 Java 52, 51, 62ms, 클래스 공유를 끈 Java 74, 68, 69ms였다. 네 회차 모두 Java가 Python보다 늦게 끝났고, 그 차이는 19–59%였다.

### 실험 7. 같은 계산을 되풀이할 때 회차별 시간

2 이상 한도 미만의 소수를 세는 같은 계산을 Java와 Python으로 짜서, 한 회차마다 걸린 시간을 쟀다(단위 마이크로초, µs).

한도 5,000 (계산이 작음)

| 실행 | 1회 | 2회 | 3회 | 4회 | 5회 | 10회 |
|---|---|---|---|---|---|---|
| JDK 25 기본(JIT 켬) | 754 | 620 | 145 | 133 | 129 | 140 |
| JDK 25 `-Xint`(해석만 함, JIT 끔) | 594 | 595 | 615 | | | |
| Python 3.14 | 4,308 | 4,281 | 5,688 | | | |

한도 200,000 (계산이 큼)

| 실행 | 1회 | 2회 | 3회 | 10회 |
|---|---|---|---|---|
| JDK 25 기본(JIT 켬) | 17,619 | 14,594 | 13,986 | 11,491 |
| JDK 25 `-Xint` | 63,879 | 103,924 | 74,840 | |
| Python 3.14 | 598,678 | 599,656 | 605,666 | |

### 실험 8. 한글이 깨지는 곳

"도서"를 UTF-8로 쓰면 `EB 8F 84 EC 84 9C`, MS949로 쓰면 `B5 B5 BC AD` 바이트가 된다. 표준 출력을 파이프로 받아 바이트를 그대로 봤다.

| 컴파일 | 실행 | JVM이 알려 준 인코딩 | "도서"의 바이트 |
|---|---|---|---|
| JDK 25 | JDK 25, 옵션 없음 | `file.encoding=UTF-8`, `native.encoding=MS949`, `stdout.encoding=MS949` | `B5 B5 BC AD` (MS949) |
| JDK 25 | JDK 25, `-Dstdout.encoding=UTF-8` | `stdout.encoding=UTF-8` | `EB 8F 84 EC 84 9C` (UTF-8) |
| JDK 17, 옵션 없음 | | | 컴파일 실패. 종료 코드 1, 오류 82줄. `unmappable character (0xEC) for encoding x-windows-949`. 오류 메시지에 인용된 소스 줄은 `?씠 JVM?씠 湲??옄瑜?`처럼 깨져 있었다 |
| JDK 17, `-encoding UTF-8` | JDK 17, `-Dsun.stdout.encoding=UTF-8` | `file.encoding=MS949`, `stdout.encoding=null` | `EB 8F 84 EC 84 9C` (UTF-8) |

처음 Gradle로 이 단계 프로그램을 실행했을 때 `./gradlew :s01_setup:run`의 마지막 줄 "Java 25에서 실행함"이 Git Bash 창에 `Java 25���� ������`로 찍혔다. 그때의 바이트는 기록하지 않았다. 원인이 위 첫 줄과 같은 MS949 출력이라는 것은 추측이다(뒤의 해석 8).

### 실험 9. Gradle 빌드 시간

빌드 = 컴파일 + 시험 5개 + jar 만들기. Gradle 배포판과 JDK는 이미 내려받은 상태에서 3번씩 쟀다(단위 초).

| 상황 | 중앙값 | 최솟값 | 최댓값 |
|---|---|---|---|
| 데몬 없이 처음부터 빌드(`--stop` 뒤 `clean build`) | 10.8 | 10.6 | 13.8 |
| 데몬이 떠 있을 때 처음부터 빌드(`clean build`) | 3.9 | 3.8 | 4.0 |
| 바뀐 것이 없을 때 다시 빌드(`build`) | 1.5 | 1.5 | 1.7 |

Gradle 출력의 작업 줄(`> Task :s01_setup:...`)을 세면, 처음부터 빌드할 때는 작업 15개 중 2개(할 일이 없어 건너뛴 작업)만 건너뛰었고, 바뀐 것이 없을 때는 작업 14개를 모두 건너뛰었다(`UP-TO-DATE`). 시험 결과 파일에는 시험 5개, 실패 0개가 기록됐다.

참고로 Gradle 배포판과 JDK 25를 내려받는 것까지 포함한 맨 처음 실행(`./gradlew :s01_setup:test :s01_setup:run`)은 58.6초였다. 이 값은 `time`으로 한 번 잰 것이고 원본 출력은 없다.

만든 jar를 JDK 25의 `java -jar build/libs/s01_setup.jar Java`로 실행하면 `2. Effective Java (Joshua Bloch, 2018)`과 `Java 25에서 실행함`이 출력됐다.

## 결과 해석

근거 종류 중 "직접 확인"은 둘로 나눠 적는다. "실행"은 실험에서 직접 본 것이고, "소스"는 스크립트나 소스 코드를 읽어서 확인한 것이다.

### 1. Java가 셋이었고, 각자 다른 곳에서 쓰였다

이 컴퓨터의 PATH에는 17, JAVA_HOME에는 21이 있었다. JAVA_HOME은 사용자 설정(21)과 시스템 설정(17)이 둘 다 있었고 프로그램에는 사용자 설정이 보였다. (근거: 직접 확인(실행). JAVA_HOME 두 값은 PowerShell로 한 번 조회했고 원본 출력은 없다)

Gradle 실행 스크립트(`gradlew`)는 JAVA_HOME이 있으면 그 Java로 Gradle을 띄우고, 없으면 PATH의 `java`를 쓴다. 그래서 Launcher JVM이 21이었다. (근거: 직접 확인(실행, 소스: `gradlew` 스크립트))

여기서 툴체인 설정이 없었다면 Gradle은 자기를 띄운 Java로 컴파일했을 것이다. 그러면 같은 저장소라도 JAVA_HOME이 다른 컴퓨터에서는 다른 Java로 컴파일된다. (근거: 문서: Gradle 툴체인 문서)

툴체인을 25로 적어 두자 Gradle은 25를 찾고, 없으니 내려받아 썼다. Gradle이 컴파일한 class 파일의 대상 버전 번호가 69였고, Gradle이 띄운 프로그램도 자기가 Java 25에서 돈다고 출력했다. (근거: 직접 확인(실행))

툴체인이 고정하는 것은 주 버전(25)과, 이 저장소에서 따로 적은 배포판(Temurin)이다. 패치 버전(25.0.5.1 같은 뒷자리)은 컴퓨터마다 그때 찾거나 내려받은 것이 쓰일 수 있다. (근거: 문서: Gradle 툴체인 문서)

데몬 JVM도 따로 정했다(`gradle-daemon-jvm.properties`). 이렇게 하면 빌드를 실제로 하는 Gradle 데몬의 Java도 컴퓨터 설정에 기대지 않는다. 다만 데몬을 띄우는 실행 스크립트 자체는 여전히 JAVA_HOME이나 PATH의 Java(17 이상)가 필요하다. (근거: 문서: Gradle 데몬 JVM 기준 문서. 데몬이 실제로 25로 떴는지는 `--version`의 "호환" 문구로만 봤고 프로세스를 직접 확인하지는 않았다)

### 2. 버전 번호는 실행을 막는다. 문법만의 문제가 아니다

Hello는 Java 1.0 시절에도 있던 문법만 쓴다. 그래도 25로 컴파일한 class 파일은 17에서 실행되지 않았다. 문법이 아니라 class 파일에 적힌 버전 번호(69)로 거절된다. (근거: 직접 확인(실행), 문서: JVM 명세 4.1절)

실무에서 이 오류가 나는 전형적인 상황은 이렇다. (근거: 추측. 아래 상황은 직접 재현하지 않았다)

- 개발자 컴퓨터에서는 Java 21로 빌드했는데, 서버나 Docker 이미지의 Java는 17이다.
- 라이브러리가 새 Java로 컴파일되어 배포됐는데, 내 프로젝트는 옛 Java로 돈다. 이때는 내 코드가 아니라 라이브러리의 class 파일 이름이 오류에 나온다.

`--release 17`은 반대 방향의 해결책이다. 라이브러리를 만드는 쪽이 "17 이상이면 다 쓸 수 있게" 배포할 때 쓴다. 서버 애플리케이션은 보통 실행 환경의 Java 버전을 빌드와 같게 맞춘다. (근거: 추측)

### 3. 소스 바로 실행은 편하지만 느리다

`java Hello.java`는 476ms로, 미리 컴파일한 `java -cp . Hello`(70ms)보다 약 7배 느렸다. 실행할 때마다 컴파일러를 메모리에 올려 컴파일하기 때문이다. (근거: 직접 확인(실행), 문서: JEP 330)

짧은 main(JEP 512)도 같은 방식이다. Java 17에서는 이 문법 자체를 모르기 때문에 "클래스가 와야 할 곳"이라는 문법 오류가 났다. (근거: 직접 확인(실행), 문서: JEP 512)

정리하면 소스 바로 실행은 연습과 짧은 도구용이고, 서버 애플리케이션은 미리 컴파일한 jar로 실행한다.

### 4. 컴파일러는 실행하지 않은 줄의 실수도 잡는다

Java는 실수가 든 줄이 실행될지와 상관없이 컴파일을 거부했다. Python은 그 줄이 실행돼도 오류를 내지 않고 틀린 값을 돌려줬다. (근거: 직접 확인(실행))

Python 쪽에 타입 힌트(`overdue_days: str`, 반환 `-> int`)를 적어 뒀지만 실행에는 아무 영향이 없었다. (근거: 직접 확인(실행))

추측: mypy 같은 타입 검사기를 따로 돌리면 반환 타입이 `int`가 아니라는 실수를 찾을 것이다. 이번에 돌려 보지는 않았다. Java는 그런 검사기가 컴파일러에 들어 있고 끌 수 없는 셈이다.

컴파일러가 잡지 못하는 실수도 있다. 실험 2, 5의 오류는 모두 컴파일은 성공한 뒤 실행할 때 났다. 2단계에서는 `null`, 형 변환처럼 실행 중에야 드러나는 실수를 본다.

### 5. 클래스 경로 오류는 이름만 보면 구분된다

| 오류 | 뜻 | 실험 |
|---|---|---|
| `ClassNotFoundException: App` | 클래스 경로 어디에도 `App.class`가 없다 | 패키지 이름을 빼고 불렀다 |
| `NoClassDefFoundError: App (wrong name: library/App)` | 파일은 찾았는데, 파일 안에 적힌 진짜 이름이 다르다 | 패키지 폴더 안에서 불렀다 |

(근거: 직접 확인(실행))

`NoClassDefFoundError`는 다른 상황에서도 난다. 컴파일할 때는 있던 클래스가 실행할 때 클래스 경로에서 빠진 경우다. 예를 들어 빌드 파일에서 라이브러리를 "컴파일할 때만 넣는" 범위(`compileOnly`)로 넣으면 컴파일은 되지만, 실행할 때 클래스 경로에 그 라이브러리가 없어서 이 오류가 난다. 의존성 범위는 9단계에서 다룬다. (근거: 추측. 이 단계에서는 재현하지 않았다)

### 6. 시작 시간은 Python과 비슷하다. 미리 만든 클래스 공유가 돕는다

'hello' 한 줄 출력에서 Java(70ms)는 Python(44ms)보다 느렸다. 네 회차 모두 Java가 느렸고 차이는 19–59%였다. 그래도 수십 ms 차이라서, "JVM은 시작이 몇 초씩 걸린다"는 말은 이 크기의 프로그램에는 맞지 않았다. (근거: 직접 확인(실행). 앞선 세 회차는 원본 없음)

클래스 공유(CDS, Class Data Sharing)를 끄면(`-Xshare:off`) 네 회차 모두 느려졌다(이번 회차 70ms에서 73ms, 앞선 회차는 51ms에서 68ms처럼 차이가 더 컸다). JDK는 자주 쓰는 기본 클래스를 미리 읽어 둔 파일을 함께 배포하고(Java 12부터, JEP 341), JVM은 시작할 때 이 파일을 그대로 메모리에 올린다. (근거: 직접 확인(실행), 문서: JEP 341)

다만 Spring Boot 앱은 수천 개의 클래스를 읽고 객체를 만들기 때문에 시작에 몇 초가 걸린다. 11단계에서 잰다. (근거: 추측)

### 7. JIT: 같은 코드를 되풀이하면 빨라진다. 처음에는 오히려 느릴 수 있다

계산이 작을 때(한도 5,000) Java는 처음 두 회차가 754µs, 620µs였다가 세 번째부터 145µs, 열 번째는 140µs로 줄었다. JIT을 끈 `-Xint`는 회차마다 594–615µs로 일정했다. (근거: 직접 확인(실행))

눈여겨볼 점은 JIT을 켠 첫 회차(754µs)가 JIT을 끈 경우(594µs)보다 느렸다는 것이다. 앞선 회차(원본 없음)에서도 같은 순서였다(758µs 대 507µs, 900µs 대 652µs, 손으로 돌린 590µs 대 473µs). 추측: JVM은 자주 쓰는 코드를 찾으려고 처음에 실행 횟수와 분기 정보를 모으고(이것도 비용이다), 기계어로 바꾸는 작업이 다른 스레드에서 CPU를 함께 쓰기 때문일 수 있다. 원인을 확인하려면 JIT 로그(`-XX:+PrintCompilation`)를 봐야 하는데 이번에는 보지 않았다.

계산이 클 때(한도 200,000)는 회차별 차이가 작았다(첫 회차 17,619µs, 열 번째 11,491µs). 추측: 첫 회차 하나가 길어서 그 안에서 JIT 컴파일이 대부분 끝났을 것이다. 회차 안의 변화는 재지 않았으므로 확인하지 못했다.

같은 계산에서 Python은 약 598,000–606,000µs로, 같은 회차끼리 견주면 JIT을 켠 Java보다 약 34–43배 느렸다. JIT을 끈 Java와 견줘도 약 5.8–9.4배 느렸다. (근거: 직접 확인(실행))

이 차이는 "숫자 계산을 되풀이하는 코드"에서 난 것이다. 서버 요청 하나는 대부분 DB와 네트워크를 기다리는 시간이라서, API 응답 시간이 이만큼 차이 나지는 않는다. 이 측정 방법 자체(`System.nanoTime()`으로 회차 재기)의 한계는 24단계에서 JMH로 다시 잰다. (근거: 추측)

서버 운영에서 이 결과가 뜻하는 것: 막 띄운 JVM은 아직 데워지지 않아서 처음 몇 초에서 몇 분 동안 응답이 느릴 수 있다. 그래서 새 서버를 띄우자마자 많은 요청을 보내지 않고 조금씩 늘리기도 한다. (근거: 추측. 서버 단위로는 재 보지 않았다)

### 8. 한글: Java 25는 소스를 UTF-8로 읽지만, 콘솔에는 MS949로 쓴다

Java 25는 `file.encoding=UTF-8`이었다. 그래서 UTF-8로 저장한 소스의 한글을 제대로 읽었다. Java 17은 `file.encoding=MS949`라서 같은 소스를 MS949로 읽다가 82줄의 오류를 내고 컴파일에 실패했다. (근거: 직접 확인(실행), 문서: JEP 400)

하지만 Java 25도 표준 출력에 쓴 바이트는 MS949였다(`stdout.encoding=MS949`). 이 값은 파일 읽기 기본값과 따로 정해진다. (근거: 직접 확인(실행: 파이프로 받은 바이트), 문서: JDK 19 변경 JDK-8283620)

문제는 출력을 Git Bash나 다른 프로그램이 UTF-8로 기대하고 받을 때 생긴다. 추측: 이 단계에서 처음 프로그램을 실행했을 때 한글이 깨진 원인이 이것이다. 그때의 바이트를 기록하지 않아서 확인하지는 못했다.

고치는 방법은 세 가지다.

| 방법 | 효과 | 한계 |
|---|---|---|
| 실행할 때 `-Dstdout.encoding=UTF-8` | 그 JVM의 표준 출력만 UTF-8로 바뀐다 | 받는 쪽(콘솔)이 MS949면 이번엔 그쪽에서 깨진다 |
| 콘솔을 UTF-8로 바꾸기(`chcp 65001`, Windows 터미널 설정) | 콘솔과 JVM이 모두 UTF-8로 맞는다 | 사용자 컴퓨터 설정을 바꾼다 |
| 서버는 로그를 파일이나 수집기로 보낸다 | 운영 서버는 Linux 컨테이너에서 UTF-8로 돈다 | 개발자 컴퓨터의 콘솔 문제는 남는다 |

(근거: 첫 줄은 직접 확인(실행). 나머지 두 줄은 추측. 이번에 해 보지 않았다)

빌드 파일에는 `options.encoding = "UTF-8"`을 적어 뒀다. Java 25에서는 기본값과 같아서 결과가 달라지지 않지만, 누군가 옛 JDK로 툴체인을 바꿨을 때 실험 8의 컴파일 실패를 막는다. (근거: 추측. 옛 JDK 툴체인으로 바꿔 보지는 않았다)

### 9. Gradle: 데몬과 바뀐 파일만 다시 하기가 빌드 시간을 줄인다

| 비교 | 시간 | 줄어든 이유 |
|---|---|---|
| 데몬 없이 처음부터 → 데몬 있을 때 처음부터 | 10.8초 → 3.9초 | JVM 시작, Gradle 자체 클래스 읽기, 빌드 설정 해석을 데몬이 이미 해 뒀다. 실험 7처럼 데몬의 JVM도 데워져 있다 |
| 데몬 있을 때 처음부터 → 바뀐 것 없이 다시 | 3.9초 → 1.5초 | 입력(소스, 설정)이 같으면 Gradle은 작업을 건너뛴다. 작업 14개가 모두 `UP-TO-DATE`였다 |

(근거: 시간과 작업 상태는 직접 확인(실행). 첫 줄의 "줄어든 이유"는 문서: Gradle 데몬 문서. 데몬이 무엇을 미리 해 뒀는지는 따로 재지 않았다)

## 얻는 것과 포기하는 것

| 선택 | 얻는 것 | 포기하는 것 | 맞는 상황 | 근거 종류 |
|---|---|---|---|---|
| A. `javac`와 `java` 직접 | ① 무슨 일이 일어나는지 다 보인다<br>② 설치 외에 필요한 것이 없다 | ① 라이브러리 내려받기, 클래스 경로, 바뀐 파일만 컴파일하기를 손으로 해야 한다<br>② 어느 JDK를 쓸지가 PATH에 달려 있다 | 원리 학습, 오류 원인 좁히기 | 직접 확인(실행) |
| B. 소스 바로 실행 | ① 파일 하나로 컴파일과 실행을 한 번에 한다<br>② Java 25에서는 클래스 선언도 필요 없다 | ① 실행할 때마다 컴파일해서 약 7배 느리게 시작했다<br>② 라이브러리를 쓰기 어렵다 | 연습, 짧은 스크립트, 문법 확인 | 직접 확인(실행), 문서 |
| C. Gradle(Wrapper와 툴체인) | ① 어느 컴퓨터에서 빌드해도 같은 Gradle 버전, 같은 Java 주 버전과 배포판을 쓴다(패치 버전은 다를 수 있다)<br>② 이 컴퓨터에서는 바뀐 것이 없으면 1.5초에 끝났다<br>③ 라이브러리와 시험을 한 명령으로 다룬다 | ① 처음 한 번은 내려받기 때문에 1분 가까이 걸렸다<br>② 데몬이 메모리를 차지한다<br>③ 빌드 파일 문법(Kotlin)을 따로 익혀야 한다<br>④ Gradle을 띄울 Java 17 이상은 여전히 컴퓨터에 있어야 한다 | 실제 프로젝트 전부. Spring Boot도 이 방식으로 만든다 | ①④는 문서, ②③은 직접 확인(실행) |

## 실무에서 흔히 하는 것

- Spring Initializr(start.spring.io)로 새 프로젝트를 만들면 Gradle Wrapper 파일과 툴체인 설정이 들어 있다. 2026-12-05에 `https://start.spring.io/metadata/client`를 조회했을 때 선택할 수 있는 Java는 27, 25, 21, 17이고 기본값은 17, Spring Boot 기본값은 4.2.0이었다. 이 저장소는 가장 최근의 장기 지원판인 25를 쓴다. (근거: 직접 확인(실행: 메타데이터 조회. 응답 원문은 남기지 않았다))
- Wrapper 파일(`gradlew`, `gradle/wrapper/`)은 저장소에 함께 넣고, Gradle 자체는 각자 설치하지 않는다. (근거: 문서: Gradle Wrapper 문서)
- `gradle-wrapper.properties`에 내려받을 파일의 확인값(`distributionSha256Sum`)을 적어 두면, 내려받은 Gradle이 바뀌었을 때 실행을 멈춘다. 이 저장소에도 적었다. (근거: 문서: Gradle Wrapper 문서. 확인값이 틀렸을 때 멈추는 것은 직접 해 보지 않았다)

## 자주 하는 실수

| 실수 | 증상 | 이 단계의 실험 |
|---|---|---|
| IDE, 명령 창, 빌드 도구가 서로 다른 JDK를 씀 | IDE에서는 되는데 명령 창 빌드는 실패하거나 그 반대 | 실험 1 |
| 배포 환경의 Java가 빌드한 Java보다 옛 버전 | 서버가 뜨자마자 `UnsupportedClassVersionError` | 실험 2 |
| 패키지 이름을 빼고 실행하거나 폴더 안에서 실행 | `ClassNotFoundException`, `NoClassDefFoundError (wrong name)` | 실험 5 |
| 콘솔 인코딩을 확인하지 않음 | 로그와 출력의 한글이 깨짐. 원인을 소스 파일 인코딩에서 찾느라 시간을 씀 | 실험 8 |
| Wrapper 없이 각자 설치한 Gradle로 빌드 | 사람마다 Gradle 버전이 달라 빌드 결과가 다름 | (재현하지 않음) |
| 대소문자 바꾸기(`toLowerCase()`)를 언어 설정 없이 부름 | 터키어 설정 컴퓨터에서 `"EFFECTIVE".toLowerCase()`가 점 없는 `ı`가 든 `"effectıve"`가 되어 검색이 빠짐 | 시험 `컴퓨터_언어가_터키어여도_대소문자를_무시하고_찾는다`. `Locale.ROOT`를 주어 고쳤다. 2단계에서 다시 다룬다 |

## 손으로 해 보기 (직접 쓰기)

정답 코드는 없다. 확인 방법만 적는다.

1. `BookCatalog`에 "출판 연도가 주어진 해 이후인 책만 돌려주기" 메서드를 추가하고 시험을 하나 쓴다. 확인: `./gradlew :s01_setup:test`가 시험 6개 통과로 끝난다.
2. 1번 메서드에서 일부러 타입 실수(연도를 `String`으로 비교)를 넣고 `./gradlew :s01_setup:compileJava`를 돌려 본다. 확인: 오류 메시지에서 파일, 줄 번호, 두 타입을 찾아 적는다.
3. `jshell`(JDK 25의 `bin` 폴더에 있다)을 띄우고 `"3" * 100`과 `"3".repeat(100).length()`를 입력해 본다. 확인: 첫 줄이 어떤 오류를 내는지, Python과 어떻게 다른지 적는다.
4. `./gradlew :s01_setup:jar`로 만든 jar를 압축 프로그램으로 열어 본다. 확인: `library/App.class`와 `META-INF/MANIFEST.MF`가 있고, `MANIFEST.MF`에 `Main-Class: library.App`이 적혀 있다.
5. `lab/s01_setup` 폴더에서 실험 스크립트를 한 번 돌린 뒤, JDK 25의 `java`로 `java -XX:+PrintCompilation -cp out/warmup Warmup 3 5000`을 실행해 본다. 확인: `countPrimes`가 몇 번째 줄에 처음 나오는지, 숫자 열(컴파일 단계)이 바뀌는지 적고, 실험 7 해석의 "추측"을 확인하거나 고친다.

## 할 수 있어야 하는 일 확인 (직접 쓰기)

1부의 확인 목록 중 이 단계와 직접 관련된 항목이다.

- [ ] 빈 폴더에서 Gradle 프로젝트를 만들고(Wrapper 포함), 외부 라이브러리 하나를 추가하고, 시험을 돌리고, 실행 가능한 jar를 만들어 `java -jar`로 실행할 수 있다. 채점 기준: ① 컴파일할 Java 버전을 빌드 파일에 적었는가 ② 다른 컴퓨터에서 `./gradlew build` 한 줄로 같은 결과가 나오는가.
- [ ] 오류 메시지를 보고 원인과 고칠 곳을 말할 수 있다. 이 단계에서는 ① `UnsupportedClassVersionError` ② `ClassNotFoundException`과 `NoClassDefFoundError`까지 확인한다.

## 아직 모르는 것

- JIT을 켠 첫 회차가 JIT을 끈 경우보다 느린 정확한 원인. JIT 로그와 JFR로 확인해야 한다(손으로 해 보기 5번, 24단계, 31단계).
- Gradle 데몬이 실제로 JDK 25로 떴는지 프로세스 수준에서 확인하지 않았다. `jps -v`나 작업 관리자로 볼 수 있다.
- Linux 컨테이너에서 같은 실험을 하면 시작 시간과 인코딩 결과가 어떻게 다른지. 21단계(Docker)에서 확인한다.
- Maven으로 같은 프로젝트를 만들면 빌드 시간과 설정 양이 어떻게 다른지. 9단계에서 짧게 비교한다.

## 참고 답

> Q1. 소스 파일(`.java`)을 컴파일러가 바이트코드(`.class`)로 바꾸고, JVM이 실행한다. 이번에 쓴 HotSpot JVM은 처음에는 해석해 실행하다가 자주 쓰는 부분을 기계어로 바꿔 빠르게 실행한다.
>
> 컴파일 단계는 타입과 문법 같은 언어 규칙 위반을 그 줄이 실행될지와 상관없이 잡는다. 글자에 100을 곱하는 실수를 Java는 컴파일을 거부해 막았고, Python은 오류 없이 글자 100개짜리 값을 돌려줬다. 대상 버전이 맞지 않는 class 파일이나 클래스 경로 실수는 컴파일러가 잡지 못하고 실행할 때 드러났다.
>
> Q2. 이 컴퓨터에는 Java가 셋 있었다(PATH 17, JAVA_HOME 21, Gradle이 내려받은 25). Gradle 실행 스크립트는 JAVA_HOME을 따랐지만, 컴파일과 실행은 툴체인에 적은 25로 했다.
>
> 대상 버전 25로 컴파일한 class 파일은 17에서 `UnsupportedClassVersionError`로 실행이 거부됐다. 그래서 컴파일할 버전은 빌드 파일의 툴체인에 적어 컴퓨터 설정에 기대지 않게 하고, 실행 환경의 Java를 그보다 낮지 않게 맞춘다.
>
> Q3. `package library;` 클래스의 진짜 이름은 `library.App`이고 파일은 `library/App.class`에 놓인다. JVM은 클래스 경로 아래에서 이 경로를 찾는다. 이름을 빼고 부르면 `ClassNotFoundException`, 파일은 찾았지만 이름이 다르면 `NoClassDefFoundError (wrong name: …)`가 난다.

## 참고 자료

- [JEP 330: Launch Single-File Source-Code Programs](https://openjdk.org/jeps/330): 소스 파일 바로 실행(Java 11)
- [JEP 512: Compact Source Files and Instance Main Methods](https://openjdk.org/jeps/512): 클래스 선언 없는 `void main()`과 `IO` 클래스(Java 25)
- [JEP 400: UTF-8 by Default](https://openjdk.org/jeps/400): 파일 읽기와 쓰기의 기본 인코딩이 UTF-8로 바뀜(Java 18)
- [JDK-8283620](https://bugs.openjdk.org/browse/JDK-8283620): 표준 출력 인코딩을 정하는 `stdout.encoding` 속성(Java 19)
- [JEP 341: Default CDS Archives](https://openjdk.org/jeps/341): 기본 클래스 공유 파일(Java 12)
- [Java 가상 머신 명세 4장 class 파일 형식](https://docs.oracle.com/javase/specs/jvms/se25/html/jvms-4.html): 버전 번호
- [Java 언어 명세 8.8.9절 기본 생성자](https://docs.oracle.com/javase/specs/jls/se25/html/jls-8.html#jls-8.8.9)
- [Gradle 툴체인 문서](https://docs.gradle.org/current/userguide/toolchains.html): 컴파일할 JDK 정하기와 자동 내려받기
- [Gradle 데몬 JVM 기준 문서](https://docs.gradle.org/current/userguide/gradle_daemon.html#sec:daemon_jvm_criteria)
- [Gradle Wrapper 문서](https://docs.gradle.org/current/userguide/gradle_wrapper.html): Wrapper 파일을 저장소에 넣는 이유, 확인값
- [Gradle 증분 빌드 문서](https://docs.gradle.org/current/userguide/incremental_build.html): `UP-TO-DATE`로 작업을 건너뛰는 조건
