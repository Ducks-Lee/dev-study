# 3. 클래스와 객체

1부(Java 핵심)의 세 번째 단계다. 2단계까지는 숫자와 날짜를 계산하는 함수만 만들었다. 이 단계에서는 책, 회원, 대여 기록을 객체로 만든다. Python에서는 객체의 속성을 아무 데서나 바꿀 수 있고, "바꾸지 마라"는 이름 약속(밑줄)으로만 알린다. Java는 접근 제한(`private`)과 `final`로 바꾸는 길을 문법에서 막을 수 있다. 그런데 막았다고 생각한 길 말고도 값이 바뀌는 길이 있다. 이 단계에서는 그 길을 하나씩 직접 열어 보고, 막는 방법과 막아서 얻는 것을 확인한다. 또 두 객체가 "같다"를 무엇으로 정하는지, 잘못 정하면 해시 집합(`HashSet`)과 해시 사전(`HashMap`)에서 어떤 일이 생기는지 재현한다.

## 이 단계가 답하는 질문

- Q7. 객체가 만들어진 뒤에 값이 바뀌지 않게 하려면 무엇을 해야 하고, 그렇게 해서 얻는 것은 무엇인가?
- Q8. 두 객체가 "같다"는 것은 무엇으로 정하고, 잘못 정하면 어디서 문제가 드러나는가?

## 한 줄 답 (직접 쓰기)

> *(아래 실험과 해석을 읽은 뒤, 두 질문에 대한 답을 내 말로 한두 문장씩 쓴다. 다 쓴 뒤 맨 아래 "참고 답"과 비교한다.)*

## 예제 서비스에 들어온 요구사항

- 요구사항: 책, 회원, 대여 기록을 객체로 만든다. 셋은 "바뀌는 것"과 "같다의 뜻"이 다르다.

| 대상 | 만든 뒤 바뀌는 것 | 같다의 뜻 | 이 단계의 타입 |
|---|---|---|---|
| 책 정보 | 없다. 정가가 바뀌면 바뀐 새 책 정보를 만든다 | 네 칸(ISBN, 제목, 저자 목록, 정가)이 모두 같으면 같다 | `Book` (record) |
| 회원 | ① 이름<br>② 등급 | 회원 번호가 같으면 같다. 이름이 바뀌어도 같은 회원이다 | `Member` (클래스) |
| 대여 기록 | 반납한 날만 "반납 안 함"에서 "반납함"으로 한 번 바뀐다. 이미 반납한 기록을 다시 반납하지 못하게 막는다(바뀌지 않는 방식에서 반납 전 값 하나를 두 곳이 각각 반납하는 경우는 막지 못한다. 해석 5) | 두 방식으로 만들어 비교한다 | ① `Rental` (클래스, 대여 번호로 같음)<br>② `ImmutableRental` (record, 모든 칸으로 같음) |

- 받는 입력의 범위: 범위 밖은 `IllegalArgumentException`, `null`은 `NullPointerException`으로 거부한다. 시험으로 길이와 개수, 날짜, 정가의 끝값과 바로 바깥 값을 확인한다(ISBN과 회원 번호는 끝값 대신 맞는 예와 틀린 예 묶음으로 확인한다).

| 값 | 받는 범위 |
|---|---|
| ISBN | 숫자(ASCII `0`–`9`, 전각 숫자는 안 됨) 13자리. 숫자 사이의 하이픈(`-`)은 하나씩 허용하고 지운 뒤 저장한다. 978 또는 979로 시작하고, 마지막 숫자(검사 숫자)가 앞 12자리로 계산한 값과 같아야 한다 |
| 책 제목 | 앞뒤 공백(`String.strip` 기준)을 지운 뒤 1글자 이상 200글자 이하. 글자 수는 `String.length`(UTF-16 단위, 2단계)로 센다 |
| 저자 목록 | ① 1명 이상 10명 이하<br>② 이름마다 앞뒤 공백을 지운 뒤 1글자 이상 100글자 이하(UTF-16 단위)<br>③ 순서를 지키고, 순서가 다르면 다른 책 정보다<br>④ 같은 이름이 겹쳐도 받는다(동명이인 공저자) |
| 정가 | 0원 이상 10억 원 이하(2단계 연체료 규칙과 같은 범위) |
| 회원 번호 | 대문자 M 뒤에 숫자 정확히 6자리(예: M000123) |
| 회원 이름 | 앞뒤 공백을 지운 뒤 1글자 이상 50글자 이하(UTF-16 단위) |
| 대여 번호 | ① 1 이상<br>② 번호 발급기(`RentalNumbers`) 하나가 낸 번호끼리만 겹치지 않는다. 발급기 둘의 번호를 섞으면 다른 대여가 같다고 나온다. 번호를 어디서 유일하게 지킬지는 DB를 붙이는 15단계에서 정한다 |
| 빌린 날 | 2000-01-01부터 2099-12-31까지. 업무 근거가 있는 범위가 아니라 실습용으로 정했다. 목적은 반납 기한(빌린 날 + 14일)이 `java.time`의 날짜 범위를 넘지 않게 하는 것이다 |
| 반납한 날 | ① 빌린 날과 같거나 뒤<br>② 검사 순서: `null`이면 `NullPointerException` → 이미 반납했으면 `IllegalStateException` → 빌린 날보다 앞서면 `IllegalArgumentException`<br>③ 바뀌지 않는 방식(`ImmutableRental`)은 저장해 둔 기록을 다시 읽는 경우를 위해 처음부터 반납한 값으로도 만들 수 있다 |

- 지금 코드에서 불편한 점: 2단계 코드는 정가와 날짜를 `long`과 `LocalDate` 낱개로 주고받았다. 책 정보를 한 묶음으로 넘기는 방법이 없고, 묶음을 만든다면 누가 언제 그 값을 바꿀 수 있는지 정해야 한다. Python 습관대로 속성을 모두 열어 두면 "정가 -1원"이나 "저자 0명"인 책이 생겨도 막을 곳이 없다.

## 개념 정리

### 클래스, 객체, 필드, 생성자

클래스는 객체를 만드는 틀이고, 객체는 그 틀로 만든 하나하나다. Python과 같다. 다른 점은 Java 클래스는 필드(객체가 들고 있는 값)를 미리 선언해야 하고, 선언하지 않은 필드는 나중에 붙일 수 없다는 것이다. Python 객체에는 `obj.new_attr = 1`처럼 아무 때나 속성을 더할 수 있다(`__slots__`를 쓰지 않으면).

생성자는 객체를 만들 때 한 번 실행되는 코드 묶음이다. 메서드와 모양이 비슷하지만 명세는 메서드로 치지 않는다(이름이 클래스 이름과 같고 돌려주는 타입이 없다). Python의 `__init__`에 해당한다. 생성자에서 입력을 검사하다 예외가 나면 `new`는 객체를 돌려주지 않고, 호출한 쪽은 그 객체를 받지 못한다. 그래서 생성자 안에서 `this`를 밖으로 넘기지만 않으면 "검사를 통과하지 못한 객체를 누군가 쓰는 일"이 없다. 이것이 생성자에서 검사하는 이유다. (근거: 문서: Java 언어 명세 8.8절, 12.5절)

### 접근 제한

필드와 메서드 앞에 붙여 누가 쓸 수 있는지 정한다. Python에는 이 문법이 없고 밑줄(`_name`, `__name`)로 약속만 한다.

| 표시 | 쓸 수 있는 곳 | Python의 비슷한 약속 |
|---|---|---|
| `private` | 그 클래스 안(같은 최상위 클래스 안의 다른 중첩 클래스 포함) | 밑줄 두 개(`__name`). Python은 이름을 바꿔 둘 뿐 막지 않는다 |
| (아무것도 안 씀) 패키지 전용 | 같은 패키지 안 | 없음 |
| `protected` | 같은 패키지 + 상속한 클래스(4단계) | 밑줄 하나(`_name`)가 비슷한 뜻으로 쓰인다 |
| `public` | 어디서나 | 밑줄 없는 이름 |

(근거: 문서: Java 언어 명세 6.6절. 다른 패키지에서 `private`, 패키지 전용, `protected` 필드를 읽으면 컴파일 오류인 것은 직접 확인(실행: 실험 7))

접근 제한은 컴파일러가 지키는 규칙이다. 실행 중에 리플렉션(8단계)을 쓰면 같은 모듈 안의 `private` 필드는 열 수 있었다(실험 7). 그래서 `private`은 보안 장치가 아니라 "실수로 건드리지 않게 하는 경계"로 봐야 한다.

### `final`

| 붙는 곳 | 뜻 |
|---|---|
| 필드 | 생성자가 끝날 때까지 꼭 한 번 값을 넣어야 하고, 그 뒤로는 다시 넣을 수 없다 |
| 지역 변수 | 한 번 넣은 뒤 다시 넣을 수 없다 |
| 클래스 | 상속할 수 없다(4단계) |
| 메서드 | 상속한 클래스가 다시 정의할 수 없다(4단계) |

`final`은 "그 칸에 다른 값을 다시 넣을 수 없다"는 뜻이지, "그 칸이 가리키는 객체가 바뀌지 않는다"는 뜻이 아니다. `final List<String> authors`의 목록에는 여전히 `add`를 할 수 있었다(실험 1의 C). 배열도 같다(실험 1의 G). (근거: 문서: Java 언어 명세 4.12.4절, 8.3.1.2절. 직접 확인(실행: 실험 1))

### 불변 객체와 방어적 복사

불변 객체는 만든 뒤에 바깥에서 볼 수 있는 상태가 바뀌지 않는 객체다. Java 표준 라이브러리의 `String`, `Integer`, `BigDecimal`, `LocalDate`가 모두 불변이다(2단계에서 썼다). 직접 만들 때는 아래를 모두 지켜야 한다. (근거: 문서: Java 공식 튜토리얼 "A Strategy for Defining Immutable Objects", 책: Effective Java 3판 아이템 17)

1. 값을 바꾸는 메서드(setter)를 두지 않는다.
2. 필드를 모두 `private final`로 둔다.
3. 상속하지 못하게 한다(`final` 클래스, 또는 record).
4. 고칠 수 있는 객체(목록, 배열, 옛 `Date`)를 받는 칸은 받을 때 복사한다. 내줄 때도 복사본이나 고칠 수 없는 보기를 내준다. 이것을 방어적 복사라고 부른다.

4번이 빠지면 1–3번을 지켜도 값이 바뀌었다. 만든 쪽이 넘겨준 원래 목록을 나중에 고치면 객체 안의 목록도 함께 바뀌었다. 같은 목록 객체를 둘이 나눠 들고 있기 때문이다(실험 1의 C와 E).

| 복사 방법 | 원래 목록을 나중에 고치면 | 꺼낸 목록에 `add` | `null` 원소 |
|---|---|---|---|
| 복사하지 않음 | 함께 바뀐다 | 된다 | 받는다 |
| `List.copyOf(원래 목록)` | 바뀌지 않는다(따로 복사한 목록) | `UnsupportedOperationException` | `NullPointerException` |
| `Collections.unmodifiableList(원래 목록)` | **함께 바뀐다**(원래 목록을 들여다보는 창일 뿐) | `UnsupportedOperationException` | 받는다 |

(근거: 직접 확인(실행: 실험 1), 문서: `List.copyOf`, `Collections.unmodifiableList` 문서)

`List.copyOf`는 이미 고칠 수 없는 목록을 받으면 복사하지 않고 그 목록을 그대로 돌려줄 수 있다고 문서에 적혀 있다. 이번 실행에서도 `List.of`로 만든 목록을 `copyOf`하자 같은 객체가 나왔다. 어차피 고칠 수 없으니 복사할 필요가 없다. 반드시 같은 객체를 돌려준다는 보장은 아니다. (근거: 직접 확인(실행: 실험 1), 문서: `List.copyOf` 문서)

### record (Java 16부터)

record는 "값을 담는 불변 클래스"를 짧게 쓰는 문법이다. `record Book(String title, long price) {}` 한 줄을 쓰면 컴파일러가 아래를 만든다(실험 3에서 `javap`로 열어 확인).

| 컴파일러가 만드는 것 | 내용 |
|---|---|
| 클래스 | `final` 클래스. `java.lang.Record`를 상속한다. 다른 클래스가 상속할 수 없다 |
| 필드 | 칸마다 `private final` 필드 하나 |
| 생성자 | 칸을 순서대로 받는 생성자 |
| 읽기 메서드 | 칸 이름과 같은 메서드(`title()`, `price()`). `getTitle()`이 아니다 |
| `equals` | 모든 칸이 같으면 같다. 문서는 참조 타입 칸은 `Objects.equals`와 같은 결과, 기본 타입 칸은 그 감싼 타입의 `compare`가 0인 것과 같은 결과라고 정한다(실제로 어떤 메서드를 부르는지는 정하지 않는다) |
| `hashCode` | 모든 칸으로 계산한다. 정확한 계산식은 문서가 정하지 않는다 |
| `toString` | `Book[title=Effective Java, price=36000]` 모양 |

(근거: 직접 확인(실행: 실험 3), 문서: Java 언어 명세 8.10절, `Record` 문서, JEP 395)

record는 칸이 아닌 객체 필드를 가질 수 없다. 넣으면 `field declaration must be static` 컴파일 오류였다(실험 3). 생성자에서 검사나 복사를 하려면 "compact 생성자"를 쓴다. 괄호와 인자 목록 없이 `Book { ... }`라고 쓰는 생성자이고, 그 안에서 인자 변수(`authors`)에 새 값을 넣으면 그 값이 필드에 들어간다.

```java
public record Book(Isbn isbn, String title, List<String> authors, long listPriceWon) {
    public Book {
        title = requireText(title, "제목", 200);   // 앞뒤 공백을 지운 값이 필드에 들어간다
        authors = List.copyOf(...);               // 방어적 복사
        if (listPriceWon < 0 || listPriceWon > 1_000_000_000L) { throw new IllegalArgumentException(...); }
    }
}
```

record가 해 주지 않는 것도 있다. 칸이 목록이나 배열이면 record도 그 목록을 복사하지 않는다(실험 1의 E). 배열 칸은 `equals`가 배열의 내용이 아니라 "같은 배열 객체인가"를 비교한다(실험 2의 e). 그래서 record에도 compact 생성자의 방어적 복사가 필요하고, 배열 대신 `List`를 칸으로 쓴다.

### `equals`와 `hashCode`의 약속

`Object.equals` 문서가 정한 약속은 다섯 가지다. 이 약속을 지키지 않으면 컬렉션이 이상하게 동작한다.

| 약속 | 뜻 |
|---|---|
| 반사성 | `x.equals(x)`는 `true` |
| 대칭성 | `x.equals(y)`가 `true`면 `y.equals(x)`도 `true` |
| 추이성 | `x.equals(y)`, `y.equals(z)`가 `true`면 `x.equals(z)`도 `true` |
| 일관성 | 비교에 쓰는 정보가 바뀌지 않으면 여러 번 물어도 같은 답 |
| `null` | `x.equals(null)`은 `false` |

그리고 `hashCode` 문서가 정한 약속이 하나 더 있다. **`equals`로 같은 두 객체는 `hashCode`도 같아야 한다.** 반대는 아니다. `hashCode`가 같아도 `equals`는 다를 수 있다(해시 충돌. `"Aa"`와 `"BB"`의 `hashCode`는 둘 다 2112였다). 또 `equals`가 다르다고 `hashCode`가 반드시 달라야 하는 것도 아니다. (근거: 문서: `Object.equals`, `Object.hashCode` 문서. 해시 충돌 값은 직접 확인(실행: 실험 2의 g))

해시 집합과 해시 사전은 `hashCode`로 찾을 자리를 좁힌 뒤 `equals`로 비교한다(`HashMap` 문서가 해시 표라고 밝힌다. 내부 칸 구조는 이번에 소스로 확인하지 않았다). 그래서 `equals`만 고치고 `hashCode`를 고치지 않으면 "같은 값"을 서로 찾지 못했다(실험 2의 b). 목록(`ArrayList`)은 `hashCode`를 쓰지 않고 처음부터 끝까지 `equals`로 비교하므로, 내용이 같은 다른 객체로도 찾았다. (근거: 직접 확인(실행: 실험 2), 문서: `HashMap`, `List.contains` 문서)

### 값과 번호로 구별하는 대상

두 객체가 "같다"는 것은 두 가지 뜻 중 하나로 정한다. 같은 프로그램에 두 종류가 섞여 있다.

| 종류 | 같다의 뜻 | 예 | 만든 뒤 바뀌나 |
|---|---|---|---|
| 값 | 담은 내용이 모두 같으면 같다 | 금액, 날짜, ISBN, 책 정보 | 바뀌지 않게 만든다. 바꾸려면 새 값을 만든다 |
| 번호로 구별하는 대상 | 번호(식별자)가 같으면 같다. 내용은 바뀔 수 있다 | 회원, 대여 기록, 주문 | 바뀔 수 있다. 번호는 바뀌지 않는다 |

설계 문헌에서는 앞쪽을 값 객체(value object), 뒤쪽을 엔티티(entity)라고 부른다. JPA(16단계)에서 "엔티티"는 DB 표의 한 줄에 대응하는 클래스를 뜻해서 뜻이 조금 다르다. 이 문서는 헷갈리지 않게 "값"과 "번호로 구별하는 대상"이라고 쓴다. (근거: 문서: Martin Fowler의 "ValueObject" 글, Eric Evans의 책 "Domain-Driven Design")

### `static`

`static`을 붙인 필드는 클래스에 하나만 있고 모든 객체가 함께 쓴다(정확히는 "한 클래스 로더가 읽어 들인 그 클래스"에 하나다. 이번 실습처럼 보통 프로그램에서는 클래스 하나에 하나라고 봐도 된다). 붙이지 않은 필드는 객체마다 따로 있다. `static` 메서드는 특정 객체 없이 부르는 메서드라서, 그 안에서는 객체 필드를 이름만으로 읽을 수 없다(`non-static variable last cannot be referenced from a static context`, 실험 5). (근거: 문서: Java 언어 명세 8.3.1.1절, 8.4.3.2절. 직접 확인(실행: 실험 5))

`static final` 상수(`MAX_PRICE_WON`처럼 바뀌지 않는 값)는 함께 써도 문제가 없다. 문제는 **바뀌는 값**을 `static`에 둘 때다. 프로그램 전체가 그 값 하나를 나눠 쓰게 되고, 시험끼리도 그 값을 나눠 쓴다(실험 5).

## Python과 비교

| 하는 일 | Python | Java | 다른 점 |
|---|---|---|---|
| 속성 막기 | ① 밑줄 약속<br>② `@dataclass(frozen=True)` | ① `private`<br>② `final`<br>③ record | Python은 `object.__setattr__`로 frozen도 바뀌었다. Java는 컴파일 오류다(리플렉션은 따로) |
| 값 클래스 짧게 쓰기 | `@dataclass` | `record` | record는 칸을 다시 넣을 수 없다(칸이 가리키는 목록은 고칠 수 있다, 실험 1의 E). dataclass는 `frozen=True`를 붙여야 다시 넣기가 막힌다 |
| 값 비교 정의 | `__eq__` | `equals` | |
| 해시 정의 | `__hash__` | `hashCode` | Python은 `__eq__`만 정하면 `__hash__`가 `None`이 되어 집합에 넣을 때 `TypeError`가 났다. Java는 아무 경고 없이 넣고 못 찾았다 |
| 고칠 수 없는 목록 | `tuple` | `List.of`, `List.copyOf` | Python `tuple`에는 `append` 메서드가 아예 없다. Java는 메서드는 있고 부르면 예외다 |
| 클래스 공용 값 | 클래스 속성 | `static` 필드 | Python은 `self.x += 1`이 객체에 새 속성을 만들어 클래스 속성을 가렸다. Java `static`은 늘 하나다 |
| 인자 순서 실수 막기 | 이름 붙여 넣기(`Book(title=..., isbn=...)`) | 전용 타입(`Isbn`) | Java에는 이름 붙여 넣기 문법이 없다 |

## 비교한 방식

### 바뀌지 않게 만드는 여섯 가지 방법 (실험 1)

같은 책 정보(제목, 저자 목록, 정가)를 여섯 가지로 만들고 바깥에서 바꿔 본다.

| 방식 | 모양 | 파일 |
|---|---|---|
| A | 필드가 모두 `public` | `plain/mutation/Mutation.java` |
| B | `private` 필드 + getter + setter (자바빈 모양) | 같은 파일 |
| C | `private final` 필드 + getter. 목록은 받은 그대로 둔다 | 같은 파일 |
| D | C + 받을 때 `List.copyOf` | 같은 파일 |
| E | record. 목록은 받은 그대로 | 같은 파일 |
| F | record + compact 생성자에서 `List.copyOf` | 같은 파일 |

이 단계의 본 코드(`Book`)는 F에 입력 검사를 더한 것이다.

### 같음을 정하는 세 가지 방법 (실험 4)

| 방식 | 같다의 뜻 | 파일 |
|---|---|---|
| 모든 칸 비교 | record 기본 `equals` | `plain/entity/EntityEquality.java`의 `MemberValue` |
| 번호만 비교, 번호는 만들 때 받음 | `id.equals(other.id)` | 같은 파일의 `MemberById`, 본 코드의 `Member` |
| 번호만 비교, 번호는 나중에 받음 | `Objects.equals(id, other.id)`. 저장 전에는 `id`가 `null` | 같은 파일의 `MemberLaterId` |

본 코드의 `Member`는 두 번째 방식이다.

```java
public final class Member {
    private final MemberId id;      // 만든 뒤 바뀌지 않는다
    private String name;            // rename()으로 바뀐다
    private Grade grade;            // changeGrade()로 바뀐다

    @Override
    public boolean equals(Object o) {
        if (this == o) return true;
        return o instanceof Member other && id.equals(other.id);
    }

    @Override
    public int hashCode() {
        return id.hashCode();       // equals에 쓴 칸(id)만으로 계산한다
    }
}
```

`Member`를 `final` 클래스로 둔 이유는 상속한 클래스가 `equals`를 다시 정의하면 대칭성이 깨지기 쉽기 때문이다. 상속과 `equals`는 4단계에서 다룬다.

### 상태가 한 번 바뀌는 대여 기록의 두 방식

| 방식 | 반납하면 | 같다의 뜻 | 파일 |
|---|---|---|---|
| 상태가 바뀌는 클래스 | `rental.returnBook(날짜)`가 그 객체의 `returnedOn` 필드를 채운다. 두 번째 부르면 `IllegalStateException` | 대여 번호 | `src/main/java/library/Rental.java` |
| 바뀌지 않는 값(record) | `open.returned(날짜)`가 반납한 날이 채워진 **새** 객체를 돌려준다. 원래 객체는 그대로다 | 다섯 칸 모두 | `src/main/java/library/ImmutableRental.java` |

```java
// 상태가 바뀌는 클래스
public void returnBook(LocalDate on) {
    Objects.requireNonNull(on, "on");
    if (returnedOn != null) throw new IllegalStateException(...);
    if (on.isBefore(rentedOn)) throw new IllegalArgumentException(...);
    this.returnedOn = on;
}

// 바뀌지 않는 값
public ImmutableRental returned(LocalDate on) {
    Objects.requireNonNull(on, "on");
    if (returnedOn != null) throw new IllegalStateException(...);
    return new ImmutableRental(rentalId, memberId, isbn, rentedOn, on);   // 생성자가 날짜 순서를 다시 검사한다
}
```

두 방식 모두 검사에 실패하면 상태를 바꾸지 않는다. 상태가 바뀌는 쪽은 검사를 모두 마친 뒤 마지막 줄에서만 필드를 바꾸고, 바뀌지 않는 쪽은 원래 객체를 아예 고치지 않는다.

### 책 번호를 글자 대신 전용 타입으로 (실험 6)

`Isbn`은 글자 하나를 감싼 record다. 생성자에서 형식과 검사 숫자를 확인하고 하이픈을 지운다. 이 타입을 받는 곳은 다시 검사하지 않는다. 또 책 번호와 제목을 모두 `String`으로 받으면 순서를 바꿔 넣어도 컴파일되지만, 책 번호를 `Isbn`으로 받으면 컴파일 오류가 난다.

### 실습 코드 구조

```
lab/s03_objects/
├── build.gradle.kts
├── src/main/java/library/
│   ├── Isbn.java              # 값: 책 번호. 형식, 검사 숫자, 하이픈 지우기
│   ├── Book.java              # 값: 책 정보(record). 입력 범위, 공백 지우기, 저자 목록 방어적 복사
│   ├── MemberId.java          # 값: 회원 번호
│   ├── Grade.java             # 값: 회원 등급(enum). 규칙은 4단계
│   ├── Member.java            # 번호로 구별하는 대상: 회원. 이름과 등급이 바뀐다
│   ├── Rental.java            # 대여 기록, 상태가 바뀌는 방식
│   ├── ImmutableRental.java   # 대여 기록, 바뀌지 않는 값 방식
│   ├── RentalNumbers.java     # 대여 번호 발급기(객체 필드)
│   └── App.java               # 시작점: 위 객체를 만들고 결과를 출력
├── src/test/java/library/
│   ├── IsbnTest.java          # 시험 16개(입력 규칙 밖 11가지 포함)
│   ├── BookTest.java          # 시험 12개
│   ├── MemberTest.java        # 시험 16개(회원 번호 규칙 밖 7가지 포함)
│   ├── RentalTest.java        # 시험 12개(두 방식을 함께 확인)
│   └── RentalNumbersTest.java # 시험 4개
├── plain/                     # 실험 1–8의 Java 예제와 같은 일을 하는 Python 예제
│   └── */bad/                 # 컴파일에 실패해야 하는 예제
├── experiment.py              # 실험 1–8
└── results.txt                # 실험 원본 출력
```

시험 수는 JUnit이 센 개수다. 여러 입력으로 되풀이하는 시험(`@ParameterizedTest`)은 입력마다 하나로 센다.

이 단계의 본 코드는 모두 도메인(규칙)이다. 입출력은 `App` 하나뿐이고, 파일이나 DB는 쓰지 않는다.

## 실험 전 내 예상 (직접 쓰기)

아래 실험 결과를 보기 전에 예상을 적는다. 틀려도 된다. 틀린 곳이 이 단계에서 배울 곳이다.

| 실험 | 내 예상 | 맞았나 |
|---|---|---|
| 1. 필드를 `private final`로 두고 setter를 없앤 클래스(C)에 저자 목록을 넘긴 뒤, 넘긴 쪽이 원래 목록에 저자를 더하면 객체의 저자 수는 바뀌는가. record(E)는 | | |
| 2. `equals`만 정하고 `hashCode`를 정하지 않은 클래스로 같은 ISBN 두 객체를 `HashSet`에 넣으면 크기는 몇인가. 10만 번 되풀이하면 몇 번이나 1이 되는가 | | |
| 2. 제목으로 `equals`와 `hashCode`를 정한 객체를 `HashSet`에 넣은 뒤 제목을 바꾸면 `contains`는. `remove`는 | | |
| 3. record는 어떤 메서드를 만들어 주는가. 배열 칸의 내용이 같은 두 record는 `equals`로 같은가 | | |
| 4. 저장 전에는 번호가 `null`인 회원 두 명(서로 다른 사람)을 번호로만 비교하면 `HashSet`에 몇 명이 들어가는가 | | |
| 5. 대여 번호 발급기의 번호를 `static`에 두고, 강남 도서관이 번호를 두 번 받은 뒤 마포 도서관이 처음 받는 번호는 | | |
| 7. 리플렉션으로 다른 클래스의 `private final` 필드를 바꿀 수 있는가. record의 칸은. `String`의 내부 필드는 | | |
| 8. 정가를 1,000만 번 바꿀 때 "필드 고치기"와 "새 record 만들기"는 몇 배 차이인가. 새 record는 정말 1,000만 개 만들어지는가 | | |

## 실험

- 환경: Windows 11 Pro, Eclipse Temurin JDK 25.0.5.1, Python 3.14.6, Gradle 9.9.3, JUnit 6.1.3
- 방법: 실험 스크립트가 `plain/`의 예제를 JDK 25의 `javac`로 컴파일해 실행하고, 같은 일을 하는 Python 예제도 실행해 출력을 기록한다. 컴파일에 실패해야 하는 예제는 기대한 오류 문구로 실패하는지 확인하고 오류 앞줄을 적는다. 실험 1의 끝에서 이 단계의 예제 프로그램(`library.App`)을 Gradle로 컴파일해 실행한다. 실험 스크립트는 JUnit 시험을 돌리지 않는다. 시험은 `./gradlew :s03_objects:test`로 따로 돌렸다(54개 통과).
- 실행한 명령 (`java-spring/lab/s03_objects` 폴더에서):

```
python experiment.py --out results.txt
```

- 원본 출력: `lab/s03_objects/results.txt`. 아래 표의 수치는 "원본 없음"으로 따로 밝힌 곳을 빼고 모두 이 파일의 값이다.
- 시간 측정의 한계: 다른 Docker 컨테이너 여러 개가 돌고 있는 컴퓨터에서 `System.nanoTime`으로 회차를 잰 값이다. 실험 8의 회차별 값은 같은 방식 안에서도 3배 넘게 흔들렸다(예: ② 22,054µs부터 72,211µs까지). 이 파일을 만들기 전에 같은 실험을 한 번 더 돌렸을 때(원본 없음)는 ② 중앙값이 24,110µs, ① 대비 약 9.9배였다. 그래서 몇 배 차이인지의 크기와 순서를 결론으로 삼는다.

### 실험 1. 만든 뒤에 값이 바뀌는 길

책 정보를 여섯 가지로 만들고, 바깥에서 네 가지 길로 바꿔 봤다. ③은 만든 쪽이 넘겨준 원래 목록(저자 1명)에 저자를 한 명 더한 뒤의 저자 수다. ④는 꺼낸 목록에 `add`를 부른 결과와, 그 뒤 객체의 저자 수다.

| 방식 | ① 필드에 직접 넣기 | ② setter | ③ 원래 목록을 고친 뒤 저자 수 | ④ 꺼낸 목록에 `add` |
|---|---|---|---|---|
| A. `public` 필드 | 됨(정가 -1) | 없음 | 2 | 됨 |
| B. `private` + setter | `private`이라 클래스 밖에서는 컴파일 오류(실험 7) | 됨(정가 -1) | 2 | 됨 |
| C. `final`, 복사 안 함 | 컴파일 오류 | 없음 | 2 | ① 됨<br>② 저자 수 3 |
| D. `final` + `List.copyOf` | 컴파일 오류 | 없음 | 1 | ① `UnsupportedOperationException`<br>② 저자 수 1 |
| E. record, 복사 안 함 | 컴파일 오류 | 없음 | 2 | ① 됨<br>② 저자 수 3 |
| F. record + `List.copyOf` | 컴파일 오류 | 없음 | 1 | ① `UnsupportedOperationException`<br>② 저자 수 1 |

①의 컴파일 오류는 둘 다 `cannot assign a value to final variable price`였다(`bad/AssignFinalField.java`, `bad/AssignRecordField.java`, 종료 코드 1).

E는 `equals`와 `hashCode`도 함께 바뀌었다. 같은 내용의 다른 record와 고치기 전에는 `equals`가 `true`였고, 원래 목록을 고친 뒤에는 `false`였다. `hashCode`도 1,692,238,476에서 -1,450,107,345로 바뀌었다.

| 그 밖의 확인 | 결과 |
|---|---|
| G. `final` 배열 필드에서 꺼낸 배열의 칸을 바꿈 | 바뀜. 넘겨준 원래 배열도 함께 바뀜 |
| 원래 목록에 더한 뒤 `Collections.unmodifiableList` 크기 | 2 (함께 바뀜) |
| 원래 목록에 더한 뒤 `List.copyOf` 크기 | 1 |
| `unmodifiableList`에 `add` | `UnsupportedOperationException` |
| `List.copyOf`에 `null` 원소가 든 목록 | `NullPointerException` |
| `List.of` 결과를 다시 `copyOf` 했을 때 같은 객체인가 | `true` |

Python:

| 시도 | 결과 |
|---|---|
| 평범한 클래스의 속성 대입 | 됨(정가 -1). 원래 목록을 고친 뒤 저자 수 2 |
| `@dataclass(frozen=True)`에 속성 대입 | `FrozenInstanceError: cannot assign to field 'price'` |
| 같은 객체에 `object.__setattr__(obj, "price", -1)` | 됨(정가 -1) |
| frozen dataclass의 `list` 칸: 원래 목록과 꺼낸 목록을 고침 | 저자 수 3 |
| frozen dataclass(`list` 칸)의 `hash` | `TypeError: unhashable type: 'list'` |
| `tuple` 칸에 `append` | `AttributeError: 'tuple' object has no attribute 'append'` |
| 밑줄 두 개 속성(`__price`)을 그 이름으로 읽기 | `AttributeError`. 바뀐 이름 `_Mangled__price`로는 대입이 됨 |

이 단계의 예제 프로그램(`App`)은 아래와 같이 출력했다.

| 확인 | 결과 |
|---|---|
| 앞뒤 공백이 있는 제목, 하이픈이 있는 ISBN으로 만든 책 | `Book[isbn=9780134685991, title=Effective Java, authors=[Joshua Bloch], listPriceWon=36000]` |
| 만든 뒤 원래 목록에 저자를 더해도 책의 저자 수 | 1 |
| 꺼낸 저자 목록에 더하기 | `UnsupportedOperationException` |
| 정가만 바꾼 새 책과 원래 책 | 30,000원, 36,000원. `equals`는 `false` |
| 회원 이름을 바꾼 뒤 회원 집합에서 찾기 | `true` |
| 같은 번호, 다른 이름의 새 회원 객체와 `equals` | `true` |
| 상태가 바뀌는 대여를 두 번 반납 | `IllegalStateException: 이미 2026-12-06에 반납한 대여다: 1` |
| 바뀌지 않는 대여의 반납 전 값과 반납 후 값 | `equals`는 `false`, 대여 번호는 같음 |

### 실험 2. `equals`와 `hashCode`를 잘못 정했을 때

모든 경우에 "같은 책"은 같은 ISBN(또는 같은 제목)을 뜻한다고 정했다.

| 경우 | 결과 |
|---|---|
| a. `equals`와 `hashCode`를 정하지 않음 | ① 같은 ISBN 두 객체를 넣은 뒤 `HashSet` 크기 2<br>② 같은 ISBN 새 객체로 `contains`는 `false` |
| b. `equals`만 정함 | ① 두 객체의 `equals`는 `true`, `hashCode`는 다름<br>② 10만 번 되풀이: 크기가 1이 된 횟수 0, 새 객체로 `contains`가 `true`인 횟수 0<br>③ `ArrayList`에 한 객체를 넣고 내용이 같은 다른 객체로 `contains`는 `true` |
| c. 바뀌는 칸(제목)으로 정하고, 넣은 뒤 제목을 바꿈 | ① `contains`는 `false`, `remove`는 `false`, 크기는 1<br>② 반복으로 꺼낸 원소는 그 객체 그대로<br>③ 같은 객체를 다시 `add` 하자 크기 2<br>④ `HashMap.get`은 `null`, 사전 크기 1<br>⑤ 서로 다른 제목 1만 개로 되풀이: 집합에서 찾은 횟수 0, 사전에서 찾은 횟수 0 |
| d. 대소문자를 무시하고 `String`과도 같다고 답하는 `equals` | ① `t.equals(s)`는 `true`, `s.equals(t)`는 `false`<br>② `[t]` 목록에 `s`로 `contains`는 `false`, `[s]` 목록에 `t`로 `contains`는 `true` |
| e. record 칸의 종류 | ① 배열 칸, 내용이 같은 두 값의 `equals`는 `false`<br>② 목록 칸은 `true` |
| f. record의 `double` 칸 | ① `Price(NaN).equals(Price(NaN))`는 `true`(`NaN == NaN`은 `false`)<br>② `Price(0.0).equals(Price(-0.0))`는 `false`(`0.0 == -0.0`은 `true`) |
| g. 해시 충돌 | `"Aa"`와 `"BB"`의 `hashCode`는 둘 다 2112, `equals`는 `false`, 둘을 넣은 집합 크기 2 |

`Objects.hash("9780134685991")`는 1,395,674,521, `"9780134685991".hashCode()`는 1,395,674,490이었다. 차이는 31이다.

Python:

| 시도 | 결과 |
|---|---|
| `__eq__`만 정한 클래스의 `__hash__` | `None` |
| 그 객체를 `set`에 넣기 | `TypeError: cannot use 'EqOnly' as a set element (unhashable type: 'EqOnly')` |
| `@dataclass`(frozen 아님) 객체를 `set`에 넣기 | `TypeError` (같은 문구) |
| `@dataclass(frozen=True)` 같은 값 두 개를 `set`에 넣은 뒤 크기 | 1 |
| 바뀌는 칸으로 `__hash__`를 정하고 넣은 뒤 제목을 바꾸기, 서로 다른 제목 1만 개 | `set`에서 찾은 횟수 0, `dict`에서 찾은 횟수 1,286 |
| `list`를 `dict` 키로 | `TypeError: cannot use 'list' as a dict key (unhashable type: 'list')` |

`dict`에서 찾은 횟수는 실행마다 달랐다. `results.txt`의 실행에서는 1,286이었고, 같은 스크립트를 따로 세 번 돌렸을 때는 1,205, 1,189, 1,240이었다(이 세 값은 원본 없음, 실험 스크립트 밖에서 확인). Python은 실행할 때마다 문자열 해시를 무작위로 바꾸기 때문이다(문서: Python `PYTHONHASHSEED` 문서).

### 실험 3. record가 만들어 주는 것

`record BookInfo(String title, long price)`에 compact 생성자(정가 0 이상 검사)를 붙이고 실행했다.

| 확인 | 결과 |
|---|---|
| `toString` | `BookInfo[title=Effective Java, price=36000]` |
| 읽기 메서드 | `title()`, `price()` |
| 같은 값의 새 객체와 비교 | ① `equals`: `true`<br>② `==`: `false` |
| 클래스 모양 | ① `isRecord()`: `true`<br>② `final` 클래스인가: `true`<br>③ 부모 클래스: `java.lang.Record` |
| 칸 목록(`getRecordComponents`) | `[title, price]` |
| 정가 -1로 만들기 | `IllegalArgumentException: 정가는 0 이상: -1` |

`javap -p`로 연 컴파일 결과:

```
final class RecordShape$BookInfo extends java.lang.Record {
  private final java.lang.String title;
  private final long price;
  RecordShape$BookInfo(java.lang.String, long);
  public final java.lang.String toString();
  public final int hashCode();
  public final boolean equals(java.lang.Object);
  public java.lang.String title();
  public long price();
}
```

생성자에 `public`이 없는 것은 record를 중첩 클래스로 선언하면서 접근 제한을 쓰지 않았기 때문이다. 컴파일러가 만드는 생성자는 record와 같은 접근 제한을 받는다. 생성자를 직접 쓰면 record와 같거나 더 넓은 접근 제한을 붙여야 한다(문서: Java 언어 명세 8.10.4절).

컴파일에 실패해야 하는 예제:

| 예제 | `javac` 오류 |
|---|---|
| record에 칸이 아닌 객체 필드(`private int timesRented;`)를 더함 | `field declaration must be static` |
| record를 상속함 | `cannot inherit from final BookInfo` |

### 실험 4. 번호로 구별하는 대상(회원)의 같음

회원 번호 M000001의 이름이 "김자바"에서 "김스프링"으로 바뀌는 상황이다.

| 방식 | 결과 |
|---|---|
| ① record(모든 칸 비교). 이름 바꾼 새 값을 만듦 | ① 옛 값을 넣은 집합에서 이름 바꾼 새 값을 찾지 못함(`contains` → `false`)<br>② 대여 수 사전에서 대여 수를 찾지 못함(`get` → `null`)<br>③ 옛 값과 다르다고 나옴(`equals` → `false`) |
| ② 번호만 비교. 같은 객체의 이름을 바꿈 | ① 집합에서 그대로 찾음(`contains` → `true`)<br>② 대여 수 사전에서 대여 수 2를 찾음<br>③ 같은 번호, 다른 이름의 새 객체와 같다고 나옴(`equals` → `true`) |
| ③ 번호만 비교하되 `Objects.equals`로 `null` 번호끼리도 같다고 봄. 번호는 저장할 때 받음(저장 전에는 `null`) | ① 번호 없는 서로 다른 회원 둘이 같다고 나옴(`equals` → `true`)<br>② 둘을 집합에 넣으면 크기 1<br>③ 집합에 넣은 뒤 번호를 받으면 찾지 못함(`contains` → `false`, 크기 1) |

### 실험 5. `static` 필드와 객체 필드

| 경우 | 결과 |
|---|---|
| 번호를 `static` 필드에 둠. 강남 도서관 객체가 두 번 발급한 뒤 마포 도서관 객체의 첫 번호 | 3 |
| 번호를 객체 필드에 둠. 같은 순서 | 1 |
| 시험 흉내, 순서 A → B (각 시험은 "첫 번호 1, 기록 1줄"을 기대) | ① A: 첫 번호 1, 기록 1줄<br>② B: 첫 번호 2, 기록 2줄 |
| 순서 B → A | ① B: 첫 번호 1, 기록 1줄<br>② A: 첫 번호 2, 기록 2줄 |
| 초기화하지 않고 같은 JVM에서 A → B를 한 번 더 | ① A: 첫 번호 3, 기록 3줄<br>② B: 첫 번호 4, 기록 4줄 |
| `static` 메서드에서 객체 필드 읽기 | 컴파일 실패: `non-static variable last cannot be referenced from a static context` |

Python에서는 클래스 속성 `last = 0`을 두고 `self.last += 1`로 번호를 냈더니, 강남이 두 번 발급한 뒤 마포의 첫 번호가 1이었고 클래스 속성 `Numbers.last`는 0 그대로였다. 클래스 속성에 넣은 `list`에 `append`하면 다른 객체에서도 그 원소가 보였다(책 수 1).

### 실험 6. 인자 순서 실수와 전용 타입

| 경우 | 결과 |
|---|---|
| Java, 책 번호와 제목을 모두 `String`으로 받는 record에 순서를 바꿔 넣음 | 컴파일과 실행이 됨. `BookByStrings[isbn=Effective Java, title=9780134685991]` |
| Java, 책 번호를 `Isbn` 타입으로 받는 record에 순서를 바꿔 넣음 | 컴파일 실패: `incompatible types: String cannot be converted to Isbn` |
| Python, 순서를 바꿔 넣음 | 오류 없음. `Book(isbn='Effective Java', title='9780134685991')` |
| Python, 이름을 붙여 넣음 | `Book(isbn='9780134685991', title='Effective Java')` |
| Python, 이름 붙이기를 강제한 생성자(`*,`)에 순서로 넣음 | `TypeError: KeywordOnlyBook.__init__() takes 1 positional argument but 3 were given` |

### 실험 7. 접근 제한과 리플렉션

패키지 `shelf`의 `Shelf` 클래스를 다른 패키지 `other`에서 썼다. 둘 다 이름 없는 모듈(모듈 설정 없이 클래스 경로로 실행)에 있다.

| 경우 | 결과 |
|---|---|
| `public` 필드 읽기 | 4 |
| 리플렉션, `setAccessible` 없이 `private` 필드 읽기 | `IllegalAccessException` |
| `setAccessible(true)` 뒤 `private` 필드 바꾸기 | 됨. `secret()`이 99를 돌려줌 |
| 같은 방법으로 생성자에서 넣은 `final` 필드 바꾸기 | 됨. `capacity()`가 -1을 돌려줌 |
| 같은 방법으로 상수 식(`= 10`)으로 넣은 `final` 필드 바꾸기 | 필드 값은 0으로 바뀌었지만 `maxBooks()`는 10을 돌려줌 |
| 같은 방법으로 record의 칸 바꾸기 | `IllegalAccessException: Can not set final long field other.Peek$Price.won to java.lang.Long` |
| JDK 클래스 `String`의 `private` 필드 `value`에 `setAccessible(true)` | `InaccessibleObjectException: Unable to make field private final byte[] java.lang.String.value accessible: module java.base does not "opens java.lang" to unnamed module` |

컴파일에 실패해야 하는 예제(다른 패키지에서 필드 세 개 읽기, 종료 코드 1):

| 읽은 필드 | `javac` 오류 |
|---|---|
| `private` | `secret has private access in Shelf` |
| 패키지 전용 | `packageOnly is not public in Shelf; cannot be accessed from outside package` |
| `protected` (상속하지 않은 클래스에서) | `forChildren has protected access in Shelf` |

Python에서는 밑줄 하나 속성은 그대로 읽혔고, 밑줄 두 개 속성은 그 이름으로는 `AttributeError`, 바뀐 이름 `_Shelf__secret`으로는 읽혔다.

### 실험 8. 필드를 고치기와 새 객체 만들기의 비용

실습 코드의 `Book`이 아니라, 칸 두 개(제목, 정가)만 있고 검사도 복사도 하지 않는 record(`CopyCost.Book`)로 쟀다. 실제 `Book.withListPrice`는 생성자에서 제목 공백 지우기, 저자 목록 복사, 범위 검사를 다시 하므로 이 표보다 더 든다. 이 표는 "새 객체를 만드는 것 자체"의 비용이다.

15회를 재고 앞 5회를 데우는 회차로 버린 뒤, 나머지 10회의 중앙값(가운데 두 값의 평균)을 적었다. 할당 바이트는 이 스레드가 힙에 할당한 양을 JVM이 센 값이다(`ThreadMXBean.getThreadAllocatedBytes`).

| 방식 | 첫 회차 | 중앙값 | ①과 비교 | 한 회차의 할당(중앙값) |
|---|---|---|---|---|
| ① 객체 하나의 정가를 1,000만 번 고침(setter) | 6,961µs | 2,261µs | 1배 | 0바이트 |
| ② 정가만 바꾼 새 record를 1,000만 번 만듦 | 56,512µs | 31,073µs | 약 14배(13.74배) | 240,000,024바이트 |
| ③ 객체 100만 개의 정가를 고침 × 10바퀴 | 23,713µs | 19,463µs | | 0바이트 |
| ④ record 100만 개를 정가만 바꾼 새 record로 바꿔 넣음 × 10바퀴 | 68,821µs | 96,134µs | ③의 약 4.9배 | 240,000,000바이트 |

②와 ④ 모두 한 회차에 새 record 1,000만 개를 만들었다. 할당은 ②가 240,000,024바이트, ④가 240,000,000바이트였다. 1,000만으로 나누면 객체 하나에 약 24바이트다. 추측: ②의 남는 24바이트는 회차 시작 때 만든 첫 record 하나로 보인다(②는 회차마다 첫 record를 새로 만들고, ④는 배열을 회차 밖에서 미리 채운다).

Python(각각 100만 번, 5회의 중앙값):

| 방식 | 중앙값 |
|---|---|
| 속성 고치기 | 64,590µs |
| 생성자로 새 객체 | 370,936µs |
| `dataclasses.replace` | 1,661,803µs |

`dataclasses.replace`의 회차별 값은 1,349,073µs부터 4,605,358µs까지 크게 흔들렸다.

## 결과 해석

근거 종류 중 "직접 확인"은 둘로 나눠 적는다. "실행"은 실험이나 시험에서 직접 본 것이고, "소스"는 코드나 class 파일을 읽어서 확인한 것이다.

### 1. `final`은 "다시 넣기"만 막는다. 불변은 방어적 복사까지 해야 완성된다

`private`과 `final`로 ①(필드에 직접 넣기)과 ②(setter)를 막아도, 목록 칸은 ③(원래 목록을 고치기)과 ④(꺼낸 목록을 고치기)로 바뀌었다(C, E). record도 마찬가지였다. 받을 때 `List.copyOf`로 복사하자 ③과 ④가 모두 막혔다(D, F). (근거: 직접 확인(실행: 실험 1))

`Collections.unmodifiableList`는 복사가 아니었다. 꺼낸 쪽이 고치는 것(④)은 막지만, 원래 목록을 가진 쪽이 고치면(③) 함께 바뀌었다. "고칠 수 없는 보기"와 "따로 떼어 낸 복사본"은 다르다. 생성자에서 받을 때는 `List.copyOf`를 쓴다. (근거: 직접 확인(실행: 실험 1), 문서: `Collections.unmodifiableList` 문서는 이것을 "보기(view)"라고 부른다)

배열은 고칠 수 없는 배열이 없다. `final` 배열 필드에서 꺼낸 배열의 칸을 바꾸자 객체 안과 넘겨준 원래 배열이 함께 바뀌었다(G). 불변 객체의 칸에는 배열 대신 `List`를 쓰고, 꼭 배열이면 받을 때와 내줄 때 모두 `clone()`으로 복사해야 한다. (근거: 직접 확인(실행: 실험 1). 배열 복사로 막는 것은 추측: 이번에 구현하지 않았다)

`List.copyOf`는 `null` 원소를 받지 않았다(`NullPointerException`). 다만 이 단계의 `Book`에서 저자 이름 `null`을 거부하는 것은 `List.copyOf`가 아니다. 이름마다 앞뒤 공백을 지우는 검사(`requireText`)가 먼저 `null`을 거부하고, `List.copyOf`는 이미 검사한 이름만 받는다. 또 이미 `List.copyOf`로 만든 목록을 다시 `List.copyOf`에 넣으면 같은 객체가 나왔는데, 문서는 이것을 약속하지 않는다("복사하지 않을 수도 있다"는 정도). 관찰로만 적어 둔다. (근거: 직접 확인(실행: 실험 1, 시험, 소스: `Book.java`), 문서: `List.copyOf` 문서)

### 2. 불변 객체로 얻는 것: 검사를 한 번만 하고, 나눠 써도 안전하고, 해시 키로 써도 된다

불변 객체로 얻는 것을 세 가지로 확인했다.

| 얻는 것 | 이 단계에서 본 것 | 근거 |
|---|---|---|
| 생성자에서 한 번 검사하면 그 뒤로 규칙이 깨지지 않는다 | `Book`과 `Isbn`은 생성자를 통과하지 못하면 만들어지지 않고, 만든 뒤에는 바꿀 길이 없다. 이 타입을 받는 곳은 다시 검사하지 않는다. 반대로 setter가 있는 B는 정가 -1이 들어갔다 | 직접 확인(실행: 실험 1, 시험) |
| 여러 곳에 나눠 줘도 한 곳이 바꿔서 다른 곳이 놀라는 일이 없다 | 복사하지 않은 E는 만든 쪽이 목록을 고치자 다른 곳이 들고 있던 같은 객체가 함께 바뀌었다 | 직접 확인(실행: 실험 1) |
| 해시 집합과 해시 사전의 키로 써도 된다 | E는 목록이 바뀌자 `hashCode`가 바뀌었다. 바뀌는 키는 실험 2의 c처럼 넣은 뒤 찾지 못하게 된다 | 직접 확인(실행: 실험 1, 2) |

여러 스레드가 함께 읽어도 안전하다는 것도 불변 객체의 이점으로 자주 꼽힌다. Java 명세는 생성자가 `this`를 밖으로 넘기지 않고 끝난 객체라면, `final` 필드에 넣은 값이 다른 스레드에서도 보인다고 보장한다. 이 단계는 스레드를 쓰지 않아서 확인하지 않았다. 반대로 `Rental`의 반납한 날처럼 `final`이 아닌 필드는 이 보장이 없다. 이 단계의 시험은 한 스레드에서 차례로 부른 경우만 확인했다. (근거: 문서: Java 언어 명세 17.5절. 23단계에서 재현한다)

포기하는 것은 "바꿀 때마다 새 객체를 만든다"는 비용이다. 실험 8에서 잰다(해석 8).

### 3. `equals`를 고치면 `hashCode`도 같은 칸으로 고친다. 둘 다 바뀌지 않는 칸으로 정한다

`equals`만 정한 b는 10만 번 되풀이에서 한 번도 같은 칸에 들어가지 않았다. 두 객체의 기본 `hashCode`가 달랐기 때문이다. 명세는 기본 `hashCode`가 객체마다 다르다고 보장하지 않으므로 "절대 같은 칸에 안 들어간다"고는 말할 수 없다. 이번 10만 번에서는 0번이었다는 것이 확인한 범위다. 어느 쪽이든 "같은 값을 찾지 못한다"는 버그이고, 가끔 찾는다면 더 찾기 어려운 버그가 된다. (근거: 직접 확인(실행: 실험 2의 b), 문서: `Object.hashCode` 문서)

`ArrayList`에서는 같은 b로 찾았다. 목록은 `hashCode`를 쓰지 않기 때문이다. 그래서 "목록으로 시험할 때는 되는데 집합으로 바꾸니 안 된다" 같은 모양으로 드러난다. (근거: 직접 확인(실행: 실험 2의 b))

`equals`와 `hashCode`를 바뀌는 칸(제목)으로 정한 c는, 집합에 넣은 뒤 제목을 바꾸자 그 객체 자신으로도 찾지 못했고(`contains`가 `false`), 지우지도 못했다(`remove`가 `false`). 반복으로 꺼내면 그 객체가 그대로 들어 있었다. 추측: 집합은 넣을 때의 `hashCode`로 정한 자리에 객체를 두고, 찾을 때는 지금의 `hashCode`로 다른 자리를 보는 것으로 보인다(내부 구조는 소스로 확인하지 않았다). 같은 객체를 다시 넣자 크기가 2가 됐다. 서로 다른 제목 1만 개로 되풀이해도 한 번도 찾지 못했다. (근거: 직접 확인(실행: 실험 2의 c), 문서: `Set` 문서는 "원소의 `equals`에 영향을 주는 값이 바뀌면 집합의 동작은 정해져 있지 않다"고 적는다)

Python은 같은 상황에서 `set`은 1만 번 중 0번, `dict`는 약 12%(실행 네 번에서 1,189–1,286번)를 찾았다. 추측: CPython의 `dict`는 칸을 찾은 뒤 "같은 객체인가"를 해시 비교보다 먼저 보고, `set`은 해시 비교를 먼저 보는 것으로 보인다. 작은 표(칸 8개)에서 바뀐 해시가 우연히 같은 칸을 가리키는 비율이 약 1/8이라 이 숫자가 나왔을 것이다. CPython 소스는 읽지 않았다. 결론은 Java와 같다. 해시 키로 쓰는 칸은 넣은 뒤 바꾸지 않는다. (근거: 수치는 직접 확인(실행). 원인은 추측)

해결은 두 가지 중 하나다. ① 해시 키로 쓰는 객체를 불변으로 만든다(record + 방어적 복사). ② 바뀌는 객체라면 `equals`와 `hashCode`를 바뀌지 않는 칸(번호)만으로 정한다. 이 단계의 `Book`은 ①, `Member`는 ②다. (근거: 직접 확인(실행: 시험))

대칭이 깨진 d는 `t.equals(s)`와 `s.equals(t)`의 답이 달랐다. 그래서 목록의 `contains`가 어느 쪽이 목록에 들어 있느냐에 따라 다른 답을 냈다. `String`과도 같다고 답하는 식으로 "다른 타입과의 같음"을 한쪽에서만 정하면 이렇게 된다. `equals`는 같은 타입끼리만 비교한다. (근거: 직접 확인(실행: 실험 2의 d), 문서: `Object.equals` 문서의 대칭성)

### 4. record는 `equals`, `hashCode`, `toString`을 맞게 만들어 준다. 배열 칸과 바뀌는 칸만 조심한다

`javap`로 열어 보니 record는 `final` 클래스였고, 칸마다 `private final` 필드와 칸 이름의 읽기 메서드, 그리고 `equals`, `hashCode`, `toString`이 들어 있었다. 손으로 쓴 클래스에서 실수하기 쉬운 "`equals`는 고쳤는데 `hashCode`는 안 고침"이 record에서는 생기지 않는다. 두 메서드를 같은 칸 목록으로 컴파일러가 만들기 때문이다. (근거: 직접 확인(실행: 실험 3, 소스: `javap -p`), 문서: `Record` 문서)

record의 `equals`는 칸 타입마다 규칙이 다르다. 배열 칸은 내용이 같아도 `false`였다. 배열의 `equals`가 "같은 배열 객체인가"이기 때문이다. `double` 칸은 `==`가 아니라 `Double.compare`로 비교해서, `NaN`끼리는 같고 `0.0`과 `-0.0`은 달랐다. 2단계에서 본 `==`의 결과와 정반대다. (근거: 직접 확인(실행: 실험 2의 e, f), 문서: `Record.equals` 문서)

record에는 칸이 아닌 객체 필드를 더할 수 없고(`field declaration must be static`), 상속할 수도 없었다(`cannot inherit from final`). "대여 횟수를 세는 필드"처럼 바뀌는 상태가 필요한 대상은 record가 맞지 않는다는 신호다. (근거: 직접 확인(실행: 실험 3))

### 5. "같다"는 대상의 종류가 정한다. 값은 모든 칸, 번호로 구별하는 대상은 번호다

회원을 record로 만들면(모든 칸 비교), 이름을 바꾼 회원은 다른 값이 됐다. 대여 수 사전에서 그 회원의 대여 수를 찾지 못했다(`null`). 회원은 이름이 바뀌어도 같은 사람이어야 하므로 이 결과는 요구사항과 맞지 않는다. 번호만 비교한 클래스는 이름을 바꿔도 집합과 사전에서 그대로 찾았다. (근거: 직접 확인(실행: 실험 4의 ①②, 시험))

번호만 비교하더라도 번호가 나중에 정해지면 문제가 생겼다. 실험의 `MemberLaterId`는 번호를 `Objects.equals`로 비교해서 `null`끼리도 같다고 봤고, 그래서 저장 전에 번호가 `null`인 서로 다른 회원 둘이 "같다"고 나와 집합에 한 명만 들어갔다(번호가 `null`이면 같은 객체일 때만 같다고 정하면 이 결과는 달라진다. 이번에는 시도하지 않았다). 집합에 넣은 뒤 번호를 받자 `hashCode`가 바뀌어 그 회원을 찾지 못했다(실험 2의 c와 같은 문제). (근거: 직접 확인(실행: 실험 4의 ③))

이 문제는 DB가 번호를 정해 주는 JPA 엔티티(16단계)에서 그대로 생긴다. 이 단계의 `Member`는 번호를 만들 때 반드시 받게 해서(`null`이면 생성자가 거부) 피했다. 번호를 나중에 받아야 하는 경우의 해결책은 16단계에서 Hibernate 문서와 함께 확인한다. (근거: 피한 방법은 직접 확인(실행: 시험). JPA에서의 해결책은 아직 확인하지 않았다)

대여 기록은 두 방식이 모두 맞을 수 있다. 바뀌지 않는 값(record) 방식에서는 반납 전 값과 반납 후 값이 `equals`로 달랐다. 그래서 "같은 대여 기록인가"를 물을 때는 `equals`가 아니라 대여 번호를 비교해야 했고, 반납 전 값이 들어 있는 집합에서 반납 후 값을 찾지 못했다. 상태가 바뀌는 방식은 반납 전후에도 대여 번호로 같았다. (근거: 직접 확인(실행: 시험 `RentalTest`))

바뀌지 않는 방식이 "반납은 한 번"을 지키는 범위도 좁다. 이미 반납한 값을 다시 반납하면 `IllegalStateException`이었지만, 반납 전 값 하나에서 `returned`를 두 번 부르면(두 곳이 같은 반납 전 값을 들고 각각 반납하는 상황) 같은 대여 번호의 서로 다른 반납 완료 값이 둘 생겼다. 값 객체는 자기 자신만 지킬 수 있고, 하나만 남기는 일은 값을 저장하는 쪽이 맡는다. 상태가 바뀌는 `Rental`은 한 객체를 함께 쓰는 한 두 번째 반납이 예외였다. (근거: 직접 확인(실행: 시험 `RentalTest`). 저장하는 쪽이 맡는다는 것은 설계 판단, 15단계에서 확인)

### 6. 바뀌는 값을 `static`에 두면 객체끼리, 시험끼리 그 값을 나눠 쓴다

번호를 `static` 필드에 둔 발급기는 강남 도서관 객체와 마포 도서관 객체가 번호를 나눠 썼다. 마포의 첫 번호가 1이 아니라 3이었다. 객체 필드에 두자 1이었다. (근거: 직접 확인(실행: 실험 5))

시험을 흉내 낸 두 함수는 "첫 번호 1, 기록 1줄"을 기대했는데, 먼저 돈 쪽만 그 기대를 채웠다. 순서를 바꾸면 실패하는 쪽도 바뀌었다. 초기화 없이 한 번 더 돌리자 번호가 3, 4로 이어졌다. 이것이 "시험을 하나씩 돌리면 통과하는데 한꺼번에 돌리면 실패하는" 모양이다. JUnit은 기본 설정(시험 객체 생명주기 `PER_METHOD`)에서 시험 메서드마다 시험 클래스의 객체를 새로 만들지만, `static` 필드는 그 객체들과 상관없이 하나로 남는다. 실험 5는 JUnit을 쓰지 않고 함수 두 개로 이 모양을 흉내 낸 것이다. (근거: 흉내 낸 결과는 직접 확인(실행: 실험 5). JUnit의 생명주기는 문서: JUnit 사용자 안내서)

추측: Spring 앱에서도 같은 문제가 생긴다. 바뀌는 값을 `static`에 두면 같은 JVM 안의 모든 요청과 모든 시험이 그 값을 나눠 쓰게 된다. 11단계에서 Spring이 객체를 하나만 만들어 나눠 주는 방식(싱글턴 빈)을 볼 때 다시 확인한다.

Python은 같은 모양의 코드가 다른 결과를 냈다. 클래스 속성 `last`에 `self.last += 1`을 하면 클래스 속성을 읽어 더한 뒤 **객체에** 새 속성을 만들었다. 그래서 마포의 첫 번호는 1이었다. 반면 클래스 속성의 `list`에 `append`하면 모든 객체가 같은 목록을 고쳤다. "대입은 객체에, 고치기는 클래스 속성에"라는 차이가 Python의 흔한 실수다. Java의 `static`은 대입이든 고치기든 늘 하나다. (근거: 직접 확인(실행: 실험 5))

### 7. 접근 제한은 컴파일러의 경계다. 리플렉션은 `private`과 `final`을 넘을 수 있다. record와 JDK 내부는 예외다

다른 패키지에서 `private`, 패키지 전용, `protected` 필드를 읽는 코드는 세 줄 모두 컴파일되지 않았다. 패키지 전용이 기본값이라서, 아무것도 쓰지 않은 필드도 다른 패키지에서는 보이지 않는다. (근거: 직접 확인(실행: 실험 7))

리플렉션으로는 같은 모듈 안 다른 클래스의 `private` 필드도, 생성자에서 넣은 `final` 필드도 바꿀 수 있었다(이번에 시도한 것은 이름 없는 모듈에 둔 보통 클래스의 객체 필드, Java 25 기본 설정이다). 객체를 불변으로 만들어도 리플렉션을 쓰는 코드(직렬화 도구, 오래된 라이브러리) 앞에서는 보장이 아니다. 이번에 시도한 것 중 막힌 것은 아래 두 가지였다. 이 밖에 `Field.set` 문서는 `static final` 필드와 숨은 클래스(hidden class)의 `final` 필드도 바꿀 수 없다고 적는다. 이 둘은 시도하지 않았다. (근거: 직접 확인(실행: 실험 7), 문서: `Field.set` 문서)

| 막힌 것 | 이유 | 근거 |
|---|---|---|
| record의 칸 | `Field.set` 문서는 `final` 필드를 바꿀 수 있는 조건으로 "그 필드를 선언한 클래스가 record가 아닐 것"을 든다 | 직접 확인(실행), 문서: `Field.set` 문서 |
| JDK 클래스(`String`)의 내부 필드 | `java.base` 모듈이 `java.lang` 패키지를 리플렉션용으로 열어 두지 않았다. 모듈(Java 9부터)이 리플렉션까지 막는다. 실행할 때 `--add-opens`로 열면 결과가 달라질 수 있다(이번에는 열지 않은 기본 설정만 확인) | 직접 확인(실행), 문서: `AccessibleObject.setAccessible` 문서 |

상수 식(`= 10`)으로 넣은 `final` 필드는 리플렉션으로 필드 값을 0으로 바꿨는데도 `maxBooks()`가 10을 돌려줬다. 컴파일러가 그 필드를 읽는 자리에 10을 그대로 박아 넣었기 때문이다. 명세는 이런 필드를 리플렉션으로 바꾸면 바뀐 값이 보이지 않을 수 있다고 적는다. (근거: 직접 확인(실행: 실험 7), 문서: Java 언어 명세 4.12.4절 상수 변수, 17.5.3절)

### 8. 새 객체를 만드는 비용은 있다. 대개는 정확성이 그 비용보다 중요하다

칸 두 개짜리 record로 정가를 1,000만 번 바꿀 때, 새 record를 만드는 방식(②)은 필드를 고치는 방식(①)보다 약 14배 느렸다(먼저 돌린 실행에서는 약 9.9배. 이 값은 원본 없음, 실험 스크립트 밖에서 확인). 객체 100만 개를 배열에 두고 바꿀 때는 약 4.9배였다(③과 ④). (근거: 직접 확인(실행: 실험 8))

새 record는 실제로 만들어졌다. 한 회차에 ②는 240,000,024바이트, ④는 240,000,000바이트를 할당했고, 둘 다 1,000만 개 × 약 24바이트다. JIT이 쓰고 버리는 객체를 만들지 않게 최적화하는 경우가 있다고 알려져 있는데, 이번 ②에서는 그러지 않았다. 추측: 회차마다 만든 객체가 다음 회차의 입력으로 이어져서 최적화가 적용되지 않은 것으로 보인다. 객체 하나가 24바이트인 이유도 추측이다. 객체 머리 부분, 제목을 가리키는 참조, `long` 정가를 더한 크기로 보인다. 31단계에서 도구로 확인한다. (근거: 할당량은 직접 확인(실행). 원인은 추측)

그래도 1,000만 번에 약 31ms다(칸 두 개, 검사 없는 record 기준. 검사와 복사를 하는 실제 `Book`은 재지 않았다). 추측: 이 비용이 문제가 되는 곳은 같은 값을 수백만 번 바꾸는 계산 반복문 정도이고, 요청 하나에서 책 정보나 대여 기록을 몇 번 바꾸는 서버 코드에서는 응답 시간에 보이지 않을 것이다. 24단계(JMH)에서 다시 잰다. (근거: 수치는 직접 확인(실행). 판단은 추측)

Python은 속성 고치기 대비 생성자로 새 객체 만들기가 약 5.7배, `dataclasses.replace`가 약 26배 느렸다. Python에서는 `replace`가 편하지만 비싸다. Java record에는 `replace`에 해당하는 표준 메서드가 없어서, 이 단계의 `Book.withListPrice`처럼 직접 쓴다. (근거: 직접 확인(실행: 실험 8))

## 얻는 것과 포기하는 것

바뀌지 않게 만드는 방법:

| 선택 | 얻는 것 | 포기하는 것 | 맞는 상황 | 근거 종류 |
|---|---|---|---|---|
| A. `public` 필드 | 코드가 가장 짧다 | ① 아무 데서나 규칙을 깨는 값을 넣는다(정가 -1)<br>② 검사할 곳이 없다 | 메서드 하나 안에서만 쓰는 임시 묶음 | ① "가장 짧다"는 소스 비교<br>② 포기하는 것은 직접 확인(실행)<br>③ 맞는 상황은 설계 판단(추측) |
| B. `private` + setter | ① 필드 이름을 감춘다<br>② setter 안에서 검사할 수는 있다(이번 실험의 setter는 검사하지 않았다) | ① 바뀌는 길이 열려 있다<br>② 목록은 그대로 샌다 | 값을 자주 바꿔야 하고, 바꿀 때마다 검사하는 대상. 추측: 옛 프레임워크가 기본 생성자와 setter를 요구하는 경우 | ① 포기하는 것은 직접 확인(실행)<br>② 맞는 상황은 설계 판단(추측) |
| D. `final` + 방어적 복사(손으로 쓴 클래스) | ① 바뀌지 않는다<br>② `equals`를 원하는 칸으로 정할 수 있다 | ① 코드가 길다<br>② `equals`와 `hashCode`를 손으로 맞춰야 한다 | record가 맞지 않는 불변 객체(상속 구조, 감춰야 할 필드) | ① 얻는 것과 포기하는 것은 직접 확인(실행, 소스)<br>② 맞는 상황은 설계 판단(추측) |
| F. record + 방어적 복사 | ① 바뀌지 않는다<br>② `equals`, `hashCode`, `toString`을 맞게 만들어 준다<br>③ 짧다 | ① 칸이 아닌 필드를 둘 수 없다<br>② 상속할 수 없다<br>③ 모든 칸이 공개 읽기 메서드가 된다<br>④ 바꿀 때마다 새 객체(실험 8의 칸 두 개짜리 record에서 약 14배, 1,000만 번에 약 31ms) | 값(금액, 번호, 책 정보, 요청과 응답 묶음) | ① 얻는 것과 포기하는 것은 직접 확인(실행, 소스)<br>② 맞는 상황은 설계 판단(추측) |

같음을 정하는 방법:

| 선택 | 얻는 것 | 포기하는 것 | 맞는 상황 | 근거 종류 |
|---|---|---|---|---|
| 정하지 않음(기본: 같은 객체인가) | 아무것도 안 써도 된다 | 같은 내용의 다른 객체를 찾지 못한다 | 같은 객체 하나만 돌려 쓰는 대상 | ① 결과는 직접 확인(실행)<br>② 맞는 상황은 설계 판단(추측) |
| 모든 칸 비교(record) | 내용이 같으면 같다 | 칸이 바뀌면 다른 값이 된다 | 값 | ① 결과는 직접 확인(실행)<br>② 맞는 상황은 설계 판단(추측) |
| 번호만 비교, 번호를 만들 때 받음 | 내용이 바뀌어도 같은 대상으로 찾는다 | ① 번호를 만들 때 알아야 한다<br>② 손으로 `equals`와 `hashCode`를 쓴다 | 번호로 구별하는 대상(회원, 대여 기록) | ① 결과는 직접 확인(실행)<br>② 맞는 상황은 설계 판단(추측) |
| 번호만 비교, 번호를 나중에 받음 | DB가 번호를 정해 줄 수 있다 | 저장 전에는 서로 다른 대상이 같다고 나오고, 해시 집합에 넣은 뒤 번호를 받으면 찾지 못한다 | 16단계에서 다시 정한다 | ① 결과는 직접 확인(실행: `Objects.equals`로 `null`끼리 같다고 본 구현)<br>② JPA에서의 모양은 16단계에서 확인 |

상태가 한 번 바뀌는 대여 기록:

| 선택 | 얻는 것 | 포기하는 것 | 맞는 상황 | 근거 종류 |
|---|---|---|---|---|
| 상태가 바뀌는 클래스(`Rental`) | ① 반납 전후에도 같은 객체, 같은 대여 기록<br>② 같은 스레드에서 이 객체를 가진 모든 곳이 반납 사실을 본다<br>③ 한 객체를 함께 쓰면 두 번째 반납이 예외다 | ① 반납 처리 메서드가 규칙(두 번 반납 금지, 날짜 순서)을 모두 지켜야 한다<br>② 여러 스레드가 함께 부르면 따로 막아야 한다(23단계) | 수명이 길고 여러 번 바뀌는 대상. 추측: JPA 엔티티가 보통 이 모양이다(16단계) | 직접 확인(실행: 시험). ②는 추측 |
| 바뀌지 않는 값(`ImmutableRental`) | ① 반납 전 값이 그대로 남는다(이력, 되돌리기에 쓰기 좋다)<br>② 나눠 써도 안전하다 | ① 반납 전후가 `equals`로 다르다. 같은 기록인지는 번호로 따로 묻는다<br>② 반납 전 값을 들고 있는 곳은 반납 사실을 모른다<br>③ 반납 전 값 하나로 두 번 반납하면 반납한 값이 둘 생긴다. 하나만 남기는 일은 저장하는 쪽이 맡는다 | 계산의 중간 결과, 이벤트(33단계), 한 번 만들고 저장하는 기록 | 직접 확인(실행: 시험). ②의 "나눠 써도 안전"은 문서: Java 언어 명세 17.5절 |

## 실무에서 흔히 하는 것

- Java 공식 튜토리얼은 불변 객체를 만드는 규칙으로 "setter 없음, 모든 필드 `private final`, 상속 금지, 고칠 수 있는 객체를 받거나 내줄 때 복사"를 든다. 이 단계의 방식 D, F와 같다. (근거: 문서: Java 튜토리얼 "A Strategy for Defining Immutable Objects")
- Spring Boot는 설정 값을 묶는 클래스(`@ConfigurationProperties`)를 record로 만들 수 있다고 문서에 적는다. 생성자로 값을 받으므로 만든 뒤 바뀌지 않는다. (근거: 문서: Spring Boot 문서의 "Constructor Binding". 14단계에서 직접 해 본다)
- 추측: 요청과 응답 본문을 담는 클래스(DTO)를 record로 만드는 방식이 쓰인다. JSON 변환 도구(Jackson)가 record를 읽고 쓸 수 있어야 하는데, 이번 단계에서 확인하지 않았다. 12단계에서 확인한다.
- Hibernate 문서에는 엔티티의 `equals`와 `hashCode`를 어떻게 정할지 다루는 절이 따로 있다. DB가 정해 주는 번호를 쓰면 실험 4의 ③과 같은 문제가 생기기 때문이다. (근거: 문서: Hibernate ORM 사용자 안내서의 "Implementing equals() and hashCode()" 절. 내용은 16단계에서 확인한다)
- 추측: 코드를 자동으로 만들어 주는 Lombok의 `@Data`는 모든 필드로 `equals`와 `hashCode`를 만들고 setter도 만든다. 바뀌는 필드가 해시 키에 들어가는 실험 2의 c와 같은 모양이 될 수 있다. 이 저장소는 Lombok을 쓰지 않는다. 쓸지 말지는 9단계에서 정한다.

## 자주 하는 실수

| 실수 | 증상 | 이 단계의 실험 |
|---|---|---|
| `final`이면 불변이라고 생각함 | 목록, 배열 칸이 바깥에서 바뀐다 | 실험 1의 C, E, G |
| 생성자에서 받은 목록을 그대로 필드에 넣음 | 만든 쪽이 원래 목록을 고치면 객체도 바뀐다. record도 같다 | 실험 1의 C, E |
| 복사 대신 `Collections.unmodifiableList`로 감쌈 | 꺼낸 쪽은 못 고치지만 원래 목록을 가진 쪽이 고치면 함께 바뀐다 | 실험 1 |
| `equals`만 다시 정하고 `hashCode`는 그대로 둠 | `HashSet`에 같은 값이 둘 들어가고 `contains`가 `false`. 목록에서는 찾아서 늦게 드러난다 | 실험 2의 b |
| 바뀌는 칸으로 `hashCode`를 정한 객체를 해시 키로 씀 | 넣은 뒤 값을 바꾸면 그 객체 자신으로도 못 찾고 못 지운다 | 실험 2의 c |
| 다른 타입과도 같다고 답하는 `equals` | `a.equals(b)`와 `b.equals(a)`가 달라서 목록 검색 결과가 넣은 쪽에 따라 바뀐다 | 실험 2의 d |
| record 칸에 배열을 씀 | 내용이 같아도 `equals`가 `false` | 실험 2의 e |
| 번호로 구별해야 하는 대상을 record로 만듦 | 이름만 바뀌어도 다른 대상이 되어 사전에서 못 찾는다 | 실험 4의 ① |
| 저장 전에 `null`인 번호로 `equals`를 정함 | 서로 다른 새 대상이 같다고 나와 집합에 하나만 남는다 | 실험 4의 ③ |
| 바뀌는 값을 `static` 필드에 둠 | 객체끼리, 시험끼리 값을 나눠 써서 시험 순서에 따라 결과가 바뀐다 | 실험 5 |
| 같은 타입 인자 여럿을 순서로 받음 | 순서를 바꿔 넣어도 컴파일된다 | 실험 6 |
| `private`이면 아무도 못 바꾼다고 생각함 | 리플렉션으로 `private final` 필드도 바뀐다 | 실험 7 |

## 손으로 해 보기 (직접 쓰기)

정답 코드는 없다. 확인 방법만 적는다. 시험과 Gradle 명령은 `java-spring/lab` 폴더에서 실행한다.

1. `Book`의 compact 생성자에서 `authors = List.copyOf(cleaned);` 줄을 `authors = cleaned;`로 바꿔 본다. 확인: `./gradlew :s03_objects:test`에서 어느 시험이 실패하는지, 실패 메시지가 무엇인지 적는다. 예상할 것: `cleaned`는 생성자 안에서 새로 만든 `ArrayList`라서 바깥에서 원래 목록을 고쳐도 책은 바뀌지 않는다(`만든_쪽이_원래_목록을_고쳐도...`는 통과). 꺼낸 목록을 고치는 시험(`꺼낸_저자_목록은_고칠_수_없다`)만 실패해야 한다. 다음으로 `Collections.unmodifiableList(cleaned)`로 바꾸면 두 시험이 모두 통과해야 하는 이유(그 보기의 원래 목록을 가진 곳이 생성자 밖에 없다)를 적고, 이번에는 `cleaned`를 거치지 않고 `Collections.unmodifiableList(authors)`로 바꾸면 어느 시험이 실패하는지 돌려 본다. 끝나면 원래대로 되돌린다.
2. `Member`의 `hashCode`를 `Objects.hash(id, name)`으로 바꿔 본다. `equals`는 그대로 둔다. 확인: `MemberTest`의 어느 시험이 실패하는지 적고, `equals`와 `hashCode`의 약속 중 어느 것을 어겼는지 설명한다.
3. "`hashCode`를 늘 1로 돌려주고 `equals`는 ISBN으로 정한" 클래스와, 비교 대상으로 "`equals`와 `hashCode`를 모두 ISBN으로 정한" 클래스를 만든다. 확인: ① 두 클래스 모두 집합에 넣고 내용이 같은 다른 객체로 찾는 것이 맞게 되는지 ② ISBN이 서로 다른 객체 10만 개(검사 숫자를 계산해 만든다)를 넣고 모두 찾을 때 두 클래스의 시간이 몇 배 차이 나는지 잰다. 약속은 지켰는데 느려진 이유를 적는다.
4. `ImmutableRental`에 "연장"(반납 기한을 7일 늘림, 한 번만)을 더한다. 바뀌지 않는 값 방식을 지켜서 새 객체를 돌려준다. 확인: 연장 전 값이 그대로인지, 연장한 값을 다시 연장하면 예외인지, 반납한 뒤 연장하면 예외인지 시험으로 쓴다. 그리고 연장 전 값을 들고 있던 곳이 다시 연장하면 무엇이 나오는지 본다(이번 단계의 반납에서 "같은 반납 전 값으로 두 번 반납하면 반납한 값이 둘 생긴다"를 시험으로 확인했다). 같은 기능을 `Rental`에 더할 때와 비교해 고친 줄 수를 센다.
5. `jshell`에서 `record P(int[] a) {}`를 만들고 `new P(new int[]{1}).equals(new P(new int[]{1}))`을 입력한다. 확인: 결과를 적고, `equals`와 `hashCode`를 직접 다시 정해 `Arrays.equals`, `Arrays.hashCode`를 쓰게 하면 결과가 어떻게 바뀌는지 본다.
6. `plain/access/src/other/Peek.java`에 `List.of("A")`로 만든 목록 객체의 내부 필드를 리플렉션으로 바꾸는 줄을 더해 본다. 확인: 어떤 예외가 나는지, 그 예외가 `String`의 경우와 같은 이유인지 적는다.

## 할 수 있어야 하는 일 확인 (직접 쓰기)

1부의 확인 목록 중 이 단계와 직접 관련된 항목이다.

- [ ] `equals`와 `hashCode`를 잘못 만든 클래스를 `HashSet`에 넣었을 때 생기는 문제를 시험으로 재현하고, `record`로 고칠 수 있다. 바뀌는 칸으로 `hashCode`를 정했을 때의 문제도 재현할 수 있다.
- [ ] 불변 객체를 만드는 조건(setter 없음, `private final`, 상속 금지, 방어적 복사)을 말하고, 하나씩 빠뜨렸을 때 값이 바뀌는 길을 코드로 보여 줄 수 있다.
- [ ] 값과 번호로 구별하는 대상을 구분하고, 각각의 `equals`를 정할 수 있다.

## 아직 모르는 것

- record 객체 하나가 24바이트인 정확한 구성(객체 머리 부분, 참조 크기). 31단계에서 도구로 본다.
- 실험 8의 ②에서 JIT이 새 객체 만들기를 없애지 않은 이유. 24단계(JMH)에서 반복문 모양을 바꿔 가며 확인한다.
- `final` 필드가 다른 스레드에서 보이는 것을 명세가 보장한다는 점(17.5절)을 실제로 깨 보는 실험. `final`을 빼면 다른 스레드가 채우기 전 값을 볼 수 있는지 23단계에서 재현한다.
- 번호를 DB가 정해 주는 엔티티의 `equals`와 `hashCode`를 어떻게 정할지. 16단계에서 Hibernate 문서와 함께 확인한다.
- Jackson이 record와 방어적 복사를 거친 목록을 어떻게 읽고 쓰는지. 12단계에서 확인한다.
- CPython `dict`가 바뀐 키를 약 12% 찾은 정확한 이유. CPython 소스를 읽지 않았다.

## 참고 답

> Q7. 필드를 모두 `private final`로 두고, setter를 두지 않고, 상속을 막고(`final` 클래스 또는 record), 목록처럼 고칠 수 있는 객체는 받을 때 `List.copyOf`로 복사한다. 마지막 조건이 빠지면 `final` 필드도 바깥에서 바뀌었다. 만든 쪽이 넘겨준 원래 목록을 고치자 객체의 저자 수가 1에서 2가 됐고, record도 같았다. `Collections.unmodifiableList`는 복사가 아니라 보기 창이라서 원래 목록이 바뀌면 함께 바뀌었다.
>
> 얻는 것은 세 가지다. 생성자에서 한 번 검사하면 그 뒤로 규칙이 깨지지 않고(setter가 있는 클래스에는 정가 -1이 들어갔다), 여러 곳에 나눠 줘도 한 곳이 바꿔서 다른 곳이 놀라는 일이 없고, 해시 키로 써도 `hashCode`가 바뀌지 않는다. 포기하는 것은 바꿀 때마다 새 객체를 만드는 비용이다. 1,000만 번 바꿀 때 필드 고치기보다 약 14배 느렸지만 시간으로는 약 31ms였다.
>
> 리플렉션은 `private final` 필드도 바꿀 수 있었다. record의 칸과 JDK 내부 필드만 막혔다.
>
> Q8. 대상의 종류가 정한다. 값(금액, ISBN, 책 정보)은 모든 칸이 같으면 같고, record가 그 `equals`와 `hashCode`를 맞게 만들어 준다. 번호로 구별하는 대상(회원, 대여 기록)은 번호만으로 `equals`와 `hashCode`를 정한다. 회원을 record로 만들면 이름만 바뀌어도 다른 회원이 되어 대여 수 사전에서 찾지 못했다.
>
> 잘못 정하면 해시 집합과 해시 사전에서 드러난다. `equals`만 고치고 `hashCode`를 그대로 두면 같은 값이 두 번 들어가고 찾지 못했다(10만 번 중 0번 찾음). 바뀌는 칸으로 `hashCode`를 정하면 넣은 뒤 값을 바꿨을 때 그 객체 자신으로도 찾지 못하고 지우지도 못했다. 목록은 `hashCode`를 쓰지 않아서 같은 실수가 드러나지 않았다. 번호가 저장할 때 정해지는 대상은 저장 전에 서로 다른 둘이 같다고 나왔다.

## 참고 자료

- [Java 언어 명세 4.12.4절 final 변수](https://docs.oracle.com/javase/specs/jls/se25/html/jls-4.html#jls-4.12.4): `final`의 뜻, 상수 변수
- [Java 언어 명세 6.6절 접근 제한](https://docs.oracle.com/javase/specs/jls/se25/html/jls-6.html#jls-6.6): `private`, 패키지 전용, `protected`, `public`
- [Java 언어 명세 8장 클래스](https://docs.oracle.com/javase/specs/jls/se25/html/jls-8.html): `static` 필드(8.3.1.1절), `final` 필드(8.3.1.2절), `static` 메서드(8.4.3.2절), 생성자(8.8절), record(8.10절)
- [Java 언어 명세 17.5절 final 필드의 의미](https://docs.oracle.com/javase/specs/jls/se25/html/jls-17.html#jls-17.5): 다른 스레드에서 보이는 값, 리플렉션으로 바꾼 상수 필드(17.5.3절)
- [JEP 395: Records](https://openjdk.org/jeps/395): record(Java 16)
- [`Record` 문서](https://docs.oracle.com/en/java/javase/25/docs/api/java.base/java/lang/Record.html): 만들어 주는 `equals`의 칸별 비교 규칙
- [`Object` 문서](https://docs.oracle.com/en/java/javase/25/docs/api/java.base/java/lang/Object.html): `equals`의 다섯 가지 약속, `hashCode`의 약속
- [`Set` 문서](https://docs.oracle.com/en/java/javase/25/docs/api/java.base/java/util/Set.html): 원소가 바뀌면 동작이 정해져 있지 않다는 경고
- [`HashMap` 문서](https://docs.oracle.com/en/java/javase/25/docs/api/java.base/java/util/HashMap.html)
- [`List.copyOf` 문서](https://docs.oracle.com/en/java/javase/25/docs/api/java.base/java/util/List.html#copyOf(java.util.Collection)): 고칠 수 없는 복사본, `null` 원소 거부
- [`Collections.unmodifiableList` 문서](https://docs.oracle.com/en/java/javase/25/docs/api/java.base/java/util/Collections.html#unmodifiableList(java.util.List)): 고칠 수 없는 보기
- [`Field.set` 문서](https://docs.oracle.com/en/java/javase/25/docs/api/java.base/java/lang/reflect/Field.html#set(java.lang.Object,java.lang.Object)): `final` 필드를 바꿀 수 있는 조건(record는 제외)
- [`AccessibleObject.setAccessible` 문서](https://docs.oracle.com/en/java/javase/25/docs/api/java.base/java/lang/reflect/AccessibleObject.html#setAccessible(boolean)): 모듈이 열어 두지 않은 패키지
- [`ThreadMXBean` 문서(com.sun.management)](https://docs.oracle.com/en/java/javase/25/docs/api/jdk.management/com/sun/management/ThreadMXBean.html): 스레드별 할당 바이트 세기
- [Java 튜토리얼: A Strategy for Defining Immutable Objects](https://docs.oracle.com/javase/tutorial/essential/concurrency/imstrat.html)
- [JUnit 사용자 안내서: 시험 객체 생명주기](https://docs.junit.org/6.1.3/user-guide/#writing-tests-test-instance-lifecycle)
- [Spring Boot 문서: Constructor Binding](https://docs.spring.io/spring-boot/reference/features/external-config.html#features.external-config.typesafe-configuration-properties.constructor-binding)
- [Hibernate ORM 사용자 안내서](https://docs.jboss.org/hibernate/orm/current/userguide/html_single/Hibernate_User_Guide.html#mapping-model-pojo-equalshashcode): Implementing equals() and hashCode()
- [Martin Fowler, ValueObject](https://martinfowler.com/bliki/ValueObject.html): 값 객체와 번호로 구별하는 대상
- 책: Joshua Bloch, Effective Java 3판, 아이템 10(`equals`), 11(`hashCode`), 17(불변)
- [Python `dataclasses` 문서](https://docs.python.org/3/library/dataclasses.html): `frozen`, `eq`와 `__hash__`, `replace`
- [Python 데이터 모델: `__hash__`](https://docs.python.org/3/reference/datamodel.html#object.__hash__): `__eq__`만 정하면 `__hash__`가 `None`이 된다
- [Python `PYTHONHASHSEED` 문서](https://docs.python.org/3/using/cmdline.html#envvar-PYTHONHASHSEED): 문자열 해시의 무작위화
- [Python 튜토리얼: 이름 바꾸기(private 변수)](https://docs.python.org/3/tutorial/classes.html#private-variables)
