# 1. TypeScript 핵심

1부(TypeScript와 Node.js 기본기)의 첫 단계다. 도서 대여 예제의 책과 대여 결과를 TypeScript 타입으로 표현하면서, Java의 타입과 어디가 같고 어디가 다른지 실험으로 확인한다.

## 이 단계가 답하는 질문

- Q1. TypeScript의 타입은 어디까지 지켜 주고, 어디서부터는 직접 확인해야 하는가?
- Q2. 모양이 같으면 같은 타입으로 보는 방식(구조적 타입)은 Java의 이름 기반 타입과 비교해 무엇이 편하고 무엇이 위험한가?

## 한 줄 답 (직접 쓰기)

> *(아래 실험과 해석을 읽은 뒤, 질문에 대한 답을 내 말로 한두 문장 쓴다. 다 쓴 뒤 맨 아래 "참고 답"과 비교한다.)*

## 예제 서비스에 들어온 요구사항

- 요구사항: 책, 대여 결과(성공, 남은 권수 없음, 대여 한도 초과)를 타입으로 표현한다.
- 지금 코드에서 불편한 점: 아직 코드가 없다. 다만 Java만 써 본 사람은 "타입을 적었으니 실행할 때도 지켜지겠지"라고 생각하기 쉽다. TypeScript에서는 이 생각이 틀리는 곳이 있어서, 그곳을 먼저 확인한다.

## 이미 배운 곳

- 밖에서 들어온 값의 검증과 오류 응답 개념은 [API 3단계](../api/03-validation-errors.md)에서 다뤘다. 이 단계는 "왜 TypeScript 타입만으로는 그 검증을 대신할 수 없는가"만 본다. 검증을 실제로 붙이는 일은 5단계에서 한다.
- Java의 타입 기초는 같은 저장소의 [Java와 Spring 학습 2단계](../java-spring/02-types.md)(타입과 기본 문법)에서 다룬다. 이 문서는 Java를 몰라도 읽을 수 있게, 비교에 쓰는 Java 코드를 짧게 함께 둔다.

## 개념 정리

### 타입 검사와 실행은 따로 돈다

이 실습에서 TypeScript 코드는 서로 따로 도는 두 명령을 거친다.

- `tsc`: 타입만 검사한다. 이 실습은 `noEmit` 설정이라 JavaScript 파일을 만들지 않는다.
- `node`: `.ts` 파일을 바로 실행한다. 이때 Node.js는 타입 표기를 공백으로 바꿀 뿐이고, 타입 검사는 하지 않는다(문서: Node.js TypeScript 문서).

그래서 `node 파일.ts`로 잘 돌았다고 해서 타입이 맞는 것은 아니다. 타입 검사는 `tsc`로 따로 해야 한다.

Node.js가 바로 실행할 수 있는 것은 "타입 표기만 지우면 JavaScript가 되는 문법"뿐이다. `enum`처럼 지우기만으로는 안 되는 문법은 기본 설정에서 실행되지 않는다. Node.js는 `tsconfig.json`을 읽지 않으므로, 가져오기 경로에는 `./book.ts`처럼 확장자를 꼭 붙인다. 이 실습의 `tsconfig.json`은 Node.js 문서가 권하는 설정(`erasableSyntaxOnly`, `verbatimModuleSyntax` 등)을 따라, 바로 실행할 수 없는 문법을 쓰면 `tsc`가 미리 알려 주게 했다.

### Java와 다른 점: 실행 중에는 타입이 남지 않는다

Java도 컴파일할 때 타입을 검사한다. 그런데 Java는 실행 중에도 객체마다 자기 클래스를 안다. 그래서 형 변환(값을 다른 타입으로 바꿔 보는 것, 예: `(Book) obj`)이 틀리면 실행 중에 `ClassCastException`으로 드러난다.

TypeScript는 실행할 때 타입 정보가 남지 않는다. 그래서 실행 중에 "이 값이 정말 `Book`인가"를 아무도 확인하지 않는다.

### 구조적 타입과 이름 기반 타입

Java는 이름으로 타입을 구분한다. `Magazine`이 `Book`과 필드가 똑같아도, `Book`을 상속하거나 구현한다고 적지 않았으면 `Book` 자리에 넣을 수 없다.

TypeScript는 모양으로 구분한다. 이 예제처럼 공개 필드로만 이루어진 객체를 변수에 담아 넘기면, 필요한 필드를 모두 가진 값은 어떤 이름으로 선언했든 그 자리에 들어간다. 공식 핸드북은 이것을 구조적 타입이라고 부르고, Java 같은 이름 기반 언어라면 같은 코드가 오류가 난다고 설명한다(문서: TypeScript 핸드북 Type Compatibility).

예외가 둘 있다.

- 함수 호출 자리에 객체를 바로 적으면서 타입에 없는 속성을 붙이면 오류가 난다(초과 속성 검사). 실험 1-3에서 확인한다.
- 클래스에 `private`이나 `protected` 필드가 있으면, 모양이 같아도 같은 클래스에서 나온 값만 호환된다(문서).

### 유니온과 좁히기

유니온은 "이 값은 A이거나 B이거나 C다"를 뜻하는 타입이다. 대여 결과처럼 종류가 정해진 값에 쓴다.

각 종류에 `kind` 같은 구분 필드를 두면, `if`나 `switch`로 `kind`를 확인한 칸 안에서 TypeScript가 타입을 그 종류로 좁혀 준다. 핸드북은 이것을 구분 필드가 있는 유니온(discriminated union)이라고 부른다(문서).

Java에서는 sealed 인터페이스와 record로 같은 모양을 만든다. 종류별 처리를 빠짐없이 했는지 switch 패턴으로 컴파일러가 확인한다. switch 패턴은 Java 17에서 미리 보기 기능으로 들어왔고, Java 21에서 정식 기능이 되었다(문서: JEP 441).

## 비교한 방식

모든 코드는 `lab/s01_typescript/`에 있다.

### 방식 A: 모양으로 받기(구조적 타입)

- 파일: `src/structural.ts`

```ts
interface Book { id: number; title: string; stock: number; }
function rentable(book: Book): boolean { return book.stock > 0; }

interface Magazine { id: number; title: string; stock: number; } // Book이라고 적은 적 없음
const magazine: Magazine = { id: 9, title: "월간 개발", stock: 1 };
const studyRoom = { id: 7, title: "스터디룸 A", stock: 3 };     // stock은 스터디룸의 남은 자리 수

rentable(magazine);  // 통과
rentable(studyRoom); // 통과. 뜻이 다른 값인데도 모양이 같아서 들어간다
```

### 방식 B: 이름표를 붙여 구분하기(브랜드 타입)

- 파일: `cases/brand_mistake.ts`

```ts
type BookId = number & { readonly __brand: "BookId" };
type MemberId = number & { readonly __brand: "MemberId" };

function loadBook(id: BookId) { ... }
const memberId = 7 as MemberId;
loadBook(memberId); // 오류: MemberId는 BookId가 아니다
loadBook(7);        // 오류: 맨 숫자도 막힌다
```

`__brand` 필드는 실제 값에는 없다. 타입 검사 때만 있는 표식이라서, 실행할 때는 그냥 숫자다.

대신 번호를 만들 때 `7 as MemberId`처럼 단언을 한 번 거쳐야 한다. 단언(`as`)은 "이 값은 이 타입이라고 내가 보증한다"고 컴파일러에게 알리는 표시다. 컴파일러는 그 말을 믿을 뿐, 실행 중에 확인하지 않는다.

### 방식 C: 구분 필드가 있는 유니온

- 파일: `src/rental.ts`

```ts
type RentalResult =
  | { kind: "ok"; rentalId: number; dueDate: string }
  | { kind: "out_of_stock"; bookId: number }
  | { kind: "limit_exceeded"; current: number; max: number };

function message(r: RentalResult): string {
  switch (r.kind) {
    case "ok": return `대여 번호 ${r.rentalId}, ...`;  // 여기서 r은 ok 종류로 좁혀짐
    ...
    default: { const unreachable: never = r; return unreachable; } // 빠뜨린 종류가 있으면 오류
  }
}
```

`default` 칸의 `never`는 "여기까지 올 수 있는 값은 없다"는 뜻이다. 처리하지 않은 종류가 남아 있으면 그 종류가 `never`에 들어갈 수 없어서 컴파일 오류가 난다. 단, 이것도 컴파일 때의 검사다. 실행 중에 선언에 없는 종류가 들어오면 막지 못한다(시험 `never 검사는 실행 중에는 아무것도 막지 않는다`에서 확인).

같은 파일의 `MemoryRepository<T extends { id: number }>`는 제네릭 예다. `id` 필드만 있으면 책이든 회원이든 저장할 수 있고, 꺼낼 때 넣은 타입 그대로 돌아온다.

Java의 `Repository<T>`와 쓰는 법은 같다. Java도 실행 중에는 `T`가 지워진다. 이것을 타입 소거라고 한다. 다만 Java는 꺼낸 값을 쓰는 곳에 컴파일러가 형 변환을 넣고 객체가 자기 클래스를 알기 때문에, 엉뚱한 값이면 실행 중에 `ClassCastException`이 난다. TypeScript에는 이런 실행 중 확인이 없다.

### Java에서는

- `java/Structural.java`: 방식 A와 같은 코드를 Java record로 쓴 것이다. 컴파일 오류가 난다.
- `java/RentalResult.java`: 방식 C를 Java sealed 인터페이스와 switch 패턴으로 쓴 것이다.
- `java/MissingCase.java`: 여기에 새 종류(`Overdue`)를 더하고 switch는 고치지 않은 것이다. 컴파일 오류가 나야 한다.

## 실험 전 내 예상 (직접 쓰기)

아래 실험 결과를 보기 전에 예상을 적는다. 틀려도 된다. 틀린 곳이 이 단계에서 배울 곳이다.

| 실험 | 내 예상 | 맞았나 |
|---|---|---|
| 1. `Magazine`과 스터디룸을 `Book` 자리에 넣으면 `tsc`가 막는가? Java는? | | |
| 1-3. 스터디룸에 `seats` 속성을 더해 변수로 넘길 때와 함수 호출 자리에 바로 적을 때 결과가 같은가? | | |
| 2. 실수 4개가 든 파일에서 `strict`를 켤 때, 끌 때, 안 적을 때 `tsc`가 몇 개를 잡는가? | | |
| 3-1. `stock`을 글자 `"2"`로 보낸 JSON을 `Book`으로 읽고 한 권을 더하면 결과는? | | |
| 3-2. 타입 오류가 있는 `.ts` 파일을 `node`로 바로 실행하면? | | |
| 4. 대여 결과에 새 종류를 더하고 메시지 함수를 고치지 않으면? Java는? | | |

## 실험

- 환경: Node.js v24.22.1, TypeScript 7.0.2, javac 17.0.20.1(PATH), javac 25.0.5.1(Java 21 기능 확인용), Windows 11
- 실행한 명령:

```
cd node-next/lab/s01_typescript
npm ci
npm test             # tsc로 src와 test를 타입 검사한 뒤 시험 8개 실행
npm run experiment   # 결과는 results.txt
```

`results.txt`는 `S01_JAVA_HOME`에 JDK 25 폴더를 주고 실행한 결과다. 이 값이 없으면 Java 21 기능 비교(실험 4의 Java 판)만 건너뛴다. 실험 스크립트는 결과가 아래 표와 다르거나 명령 실행이 실패하면 `results.txt`를 쓰지 않고 실패로 끝난다.

실험 2는 `tsconfig.json`을 읽지 않고, `strict`만 바꿔 가며 같은 파일을 검사했다.

| 실험 | 결과 |
|---|---|
| 1. 모양이 같은 다른 타입 | `tsc` 오류 0개. 실행 결과 `{"magazine":true,"studyRoom":true}`. Java는 `incompatible types: Magazine cannot be converted to Book`으로 컴파일 실패 |
| 1-2. 브랜드 타입을 섞어 씀 | `tsc` 오류 2개(회원 번호를 넣은 줄, 맨 숫자를 넣은 줄) |
| 1-3. 남는 속성(`seats`)이 있는 객체 | 변수로 넘긴 줄은 통과. 호출 자리에 바로 적은 줄만 오류 1개: `'seats' does not exist in type 'Book'` |
| 2. `strict` 켬 | 오류 4개(4개 모두 잡음) |
| 2. `strict` 끔 | 오류 0개 |
| 2. `strict` 안 적음 | 오류 4개. TypeScript 7.0.2에서는 기본값이 켜짐이다 |
| 2-2. `strict`를 끄고 통과한 코드를 실행 | 없는 책의 제목을 읽는 줄에서 `TypeError: Cannot read properties of undefined (reading 'title')`가 났다. 실험 코드가 이 오류를 잡아서 출력했다 |
| 3-1. 글자 `stock` | `tsc` 오류 0개. 실행하면 `typeof stock`은 `string`, 한 권 더한 결과는 `"21"` |
| 3-2. 타입 오류가 있는 파일을 바로 실행 | `tsc`는 오류 1개. `node`는 종료 코드 0으로 끝까지 돌고 `{"sum1":"21","sum2":"31"}`을 출력 |
| 4. 새 종류를 처리하지 않음 | `tsc` 오류 1개: `Type '{ kind: "overdue"; days: number; }' is not assignable to type 'never'` |
| 4. Java 판 | `RentalResult.java`는 javac 25로 컴파일 성공. `MissingCase.java`는 `the switch expression does not cover all possible input values`로 실패 |

`strict`를 켰을 때 잡힌 오류 4개는 아래와 같다. 셋은 값이 없을 수 있는데(`undefined`나 `null`) 확인하지 않은 실수이고, 하나는 인자 타입을 적지 않은 실수다.

| 줄 | 실수 | 오류 |
|---|---|---|
| 8 | 찾지 못했을 수 있는 책의 `title`을 바로 읽음 | `TS18048: 'book' is possibly 'undefined'` |
| 12 | 함수 인자 타입을 안 적음(아무 값이나 받는 `any`가 됨) | `TS7006: Parameter 'book' implicitly has an 'any' type` |
| 22 | 없을 수 있는 전화번호를 확인 없이 자름 | `TS18048: 'm.phone' is possibly 'undefined'` |
| 28 | `string`으로 선언해 `null`을 넣을 수 없는 변수에 `null`을 넣음 | `TS2322: Type 'null' is not assignable to type 'string'` |

## 결과 해석

### 실험 1: 이름이 아니라 모양을 본다

TypeScript는 이름을 보지 않는다. 그래서 테스트용 가짜 객체를 따로 선언하지 않고 바로 만들 수 있다.

대신 스터디룸처럼 뜻이 전혀 다른 값도 모양만 같으면 들어간다. 책 번호와 회원 번호처럼 둘 다 `number`인 값은 더 쉽게 섞인다. 섞이면 사고가 나는 값에만 브랜드를 붙이면 된다.

초과 속성 검사는 객체를 호출 자리에 바로 적을 때만 걸렸다. 변수에 담았다가 넘기면 남는 속성을 따지지 않았다. 그러니 이 검사를 "모양이 다르면 막아 준다"는 보장으로 믿으면 안 된다.

### 실험 2: strict를 끄면 아무것도 잡지 못한다

`strict`는 옵션 하나가 아니라 여러 검사(값이 없을 수 있는지 검사, 타입 없는 인자 금지 등)를 한꺼번에 켜는 스위치다. 끄면 같은 실수 4개를 하나도 잡지 못했고, 그 코드는 실행하자 `TypeError`가 났다.

TypeScript 6.0부터 기본값이 켜짐으로 바뀌었다(문서: TypeScript 6.0 발표). 그래도 옛 버전에서 만든 프로젝트나 `"strict": false`를 적은 프로젝트가 있다. 새 프로젝트에 들어가면 이 값부터 확인한다.

### 실험 3: 밖에서 온 값은 아무도 확인하지 않는다

`JSON.parse`의 결과는 `any`다. `any`는 어떤 타입 자리에도 들어가므로, `as Book`을 적지 않아도 `Book`을 돌려주는 함수에서 그대로 통과한다. 단언을 적어도 실행 중 검사가 생기지는 않는다.

그래서 글자 `"2"`가 그대로 들어가 더하기가 이어 붙이기(`"21"`)가 되었다. 요청 본문, DB 결과, 외부 API 응답처럼 밖에서 오는 값은 모두 같은 처지다. 이것이 5단계에서 Zod로 실행 중 검증을 붙이는 이유다.

실험 3-2처럼 Node.js가 `.ts`를 바로 실행하는 기능은 타입을 지우기만 한다. 개발 중에 `node`로만 돌려 보면 타입 오류를 영영 못 볼 수 있다. 그래서 이 실습은 `npm test`가 시험 전에 `tsc` 검사를 먼저 돌리게 했다. 실제 서비스에서는 배포 전 자동 검사에도 넣는다.

### 실험 4: 새 종류를 빠뜨린 곳을 컴파일러가 찾는다

유니온과 `never`를 쓰면 "새 종류를 더했는데 처리를 빠뜨린 곳"을 컴파일러가 찾아 준다. Java도 sealed 인터페이스와 switch 패턴으로 같은 오류를 냈다. 대여 상태, 결제 상태처럼 종류가 자주 늘어나는 값에 특히 쓸모 있다.

다만 TypeScript에서 이 검사는 컴파일 때만 있다. 밖에서 선언에 없는 종류가 들어오면 `message` 함수는 글자 대신 객체를 그대로 돌려주었다(시험으로 확인). 그래서 밖에서 오는 값은 여기서도 5단계의 검증을 거쳐야 한다.

## 얻는 것과 포기하는 것

| 선택 | 얻는 것 | 포기하는 것 | 맞는 상황 | 근거 종류 |
|---|---|---|---|---|
| 모양으로 받기(기본) | ① 가짜 객체를 선언 없이 만든다<br>② 다른 모듈의 객체를 변환 없이 넘긴다 | 뜻이 다른 값이 모양만 같아도 통과한다 | 대부분의 객체 | 직접 확인 |
| 브랜드 타입 | 같은 `number`나 `string`인 값끼리 섞이는 실수를 막는다 | 값을 만들 때마다 단언(`as`)이 필요하고, 실행 중에는 아무것도 막지 않는다 | 책 번호와 회원 번호, 금액과 수량처럼 섞이면 사고가 나는 값 | 직접 확인 |
| 구분 필드가 있는 유니온 | 종류별로 필드를 다르게 갖고, 처리를 빠뜨리면 컴파일 오류 | ① 구분 필드(`kind`)를 모든 종류에 둬야 한다<br>② 실행 중 잘못된 값은 막지 못한다 | 대여 결과, 상태 값처럼 종류가 정해진 값 | 직접 확인, 문서 |
| `strict` 켜기 | 값이 없을 수 있는 곳과 타입 없는 인자를 미리 잡는다 | 옛 코드에 켜면 오류가 한꺼번에 많이 난다 | 새 프로젝트는 항상. 옛 프로젝트는 파일 단위로 조금씩 | 직접 확인, 문서 |
| `.ts`를 Node.js로 바로 실행 | 변환 단계 없이 바로 실행한다 | ① 타입 검사를 하지 않는다<br>② `enum`처럼 지우기만으로 안 되는 문법은 기본 설정에서 쓸 수 없다 | 실험 스크립트, 작은 도구. 서버는 `tsc` 검사를 따로 돌린다는 전제에서 | 직접 확인, 문서 |

## 실제 사례

- 이 단계는 언어 기본기라서 회사 사례를 따로 찾지 않았다. 실행 중 검증이 없어서 생긴 장애 사례는 5단계(Zod)에서 찾는다.

## 할 수 있어야 하는 일 확인 (직접 쓰기)

- [ ] `strict`를 켠 프로젝트를 만들고, 타입 검사(`tsc`)와 실행(`node`)이 서로 다른 일이라는 것을 예를 들어 설명할 수 있다.
- [ ] 같은 모양의 다른 타입이 통과하는 예와, 그것을 막는 브랜드 타입을 직접 쓸 수 있다.
- [ ] 대여 결과를 구분 필드가 있는 유니온으로 만들고, 새 종류를 더했을 때 처리를 빠뜨린 곳이 컴파일 오류로 드러나게 할 수 있다.

## 아직 모르는 것

- 데코레이터처럼 NestJS가 쓰는 문법이 Node.js의 타입 지우기만으로 실행되는지는 확인하지 않았다. 8단계에서 확인한다.
- Java 17의 미리 보기 기능으로 switch 패턴을 컴파일하는 것은 해 보지 않았다. 이 실습은 Java 21 이상(여기서는 25)으로만 확인했다.

## 참고 답

- Q1: 타입은 `tsc`가 검사할 때, 내 코드 안에서 오가는 값만 지켜 준다. 실행할 때는 타입이 지워져서 밖에서 들어온 JSON의 글자 `"2"`가 그대로 통과했고, 타입 오류가 있는 파일도 `node`로 바로 돌았다(직접 확인). 그래서 밖에서 들어오는 값은 실행 중에 직접 검사하고(5단계), `tsc` 검사는 시험이나 배포 전에 따로 돌린다. `strict`를 끄면 실수 4개(값이 없을 수 있는 곳 3개, 타입 없는 인자 1개)를 하나도 잡지 못했다(직접 확인).
- Q2: 모양으로 비교하는 덕분에 가짜 객체나 다른 모듈의 객체를 쉽게 넘긴다. 대신 스터디룸 정보가 책 자리에 들어가는 것처럼 뜻이 다른 값도 통과한다. Java는 같은 상황에서 컴파일 오류를 냈다(직접 확인). 섞이면 안 되는 값은 브랜드 타입으로, 종류가 정해진 값은 구분 필드가 있는 유니온으로 막는다. 둘 다 컴파일 때의 검사라서 실행 중 값은 따로 검증해야 한다(직접 확인).

## 참고 자료

- TypeScript 핸드북, Type Compatibility(구조적 타입과 이름 기반 타입, `private` 멤버): https://www.typescriptlang.org/docs/handbook/type-compatibility.html
- TypeScript 핸드북, Narrowing(구분 필드가 있는 유니온, `never`로 빠진 종류 찾기): https://www.typescriptlang.org/docs/handbook/2/narrowing.html
- TypeScript 6.0 발표(`strict` 기본값이 켜짐으로 바뀜, `types` 기본값이 빈 목록으로 바뀜): https://devblogs.microsoft.com/typescript/announcing-typescript-6-0/
- Node.js 24 문서, Modules: TypeScript(타입 지우기, 타입 검사를 하지 않음, 확장자 필수, 24.12.0에서 안정 기능, 권장 `tsconfig.json` 설정): https://nodejs.org/docs/latest-v24.x/api/typescript.html
- JEP 441, Pattern Matching for switch(Java 21에서 정식 기능): https://openjdk.org/jeps/441
