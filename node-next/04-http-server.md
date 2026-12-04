# 4. HTTP 서버: 프레임워크 없이, Express, Fastify

1부(TypeScript와 Node.js 기본기)의 네 번째 단계다. 도서 대여 API의 주소 세 개를 세 가지 방식으로 만든다. 프레임워크 없이(`node:http`), Express, Fastify다. 그리고 프레임워크가 대신 해 주는 일이 무엇인지, 직접 짜면 무엇을 빠뜨리기 쉬운지 실험으로 확인한다.

## 이 단계가 답하는 질문

- Q5. 프레임워크 없이, Express, Fastify 중 무엇으로 서버를 시작하고, 고른 프레임워크가 대신 해 주는 일은 무엇인가?

## 한 줄 답 (직접 쓰기)

> *(아래 실험과 해석을 읽은 뒤, 질문에 대한 답을 내 말로 한두 문장 쓴다. 다 쓴 뒤 맨 아래 "참고 답"과 비교한다.)*

## 예제 서비스에 들어온 요구사항

- 요구사항: 책 목록(`GET /books`), 책 한 권(`GET /books/:id`), 대여(`POST /rentals`, 본문 `{"bookId": 1}`)를 HTTP API로 연다. 잘못된 요청에는 JSON으로 이유를 알려 준다.
- 지금 코드에서 불편한 점: 2단계 서버는 `switch` 문 하나로 주소를 나눴고, 본문을 읽지 않았다. 대여 요청은 본문을 읽어야 한다. 그러면 본문이 너무 크거나, JSON이 깨졌거나, 아주 느리게 오는 경우를 누군가 처리해야 한다.

## 이미 배운 곳

- 상태 코드와 메서드: [API 1단계](../api/01-http-basics.md). 주소 설계: [API 2단계](../api/02-rest-design.md). 입력 검증과 오류 응답의 모양: [API 3단계](../api/03-validation-errors.md). 이 문서는 이 내용을 다시 설명하지 않는다.
- 본문 크기 상한을 두는 이유(자원 소비 제한 없음, OWASP API4)와 본문을 아주 느리게 보내는 요청: [API 13단계](../api/13-security.md). 그 단계에서는 FastAPI 앞에 64KiB 제한을 직접 달았고, 요청 전체를 받는 시간 상한은 앞단 프록시([API 15단계](../api/15-deploy.md)의 Caddy)에 맡겼다.
- 부하 시험 도구와 지표 읽는 법: [API 16단계](../api/16-load.md).
- 이벤트 루프와 "기다리는 일" 대 "계산하는 일": [2단계](02-node-runtime.md).
- Spring MVC가 요청을 컨트롤러까지 넘기는 과정은 [Java와 Spring 학습](../java-spring/README.md) 12단계(Spring MVC 요청 처리, 준비 중)에서, 입력 검증과 오류 응답은 13단계(준비 중)에서 다룬다.
- 이 단계의 검증은 손으로 하는 최소 검증과 Fastify 스키마까지만 한다. 검증 규칙에서 타입을 만들고 오류를 RFC 9457 모양으로 맞추는 일은 5단계(Zod)에서 한다.

## 개념 정리

### 프레임워크가 대신 해 주는 일

`node:http`는 연결을 받고, 요청 줄과 머리글을 읽고, 본문을 조각(스트림)으로 넘겨준다. 요청 전체를 받는 시간 제한도 `node:http`가 건다. 그 뒤의 일, 곧 본문 조각을 모아 JSON으로 읽고 검사하는 일부터는 직접 짜거나 프레임워크에 맡긴다.

| 할 일 | `node:http`만 쓸 때 | Express 5 | Fastify 5 |
|---|---|---|---|
| 연결 관리, 머리글 읽기, 본문 조각 넘기기 | 해 준다 | `node:http` 위에서 돈다 | `node:http` 위에서 돈다 |
| 주소 나누기(`/books/:id`) | 직접 짠다(if와 정규식) | 라우터 | 라우터 |
| 본문 조각 모으기와 JSON 변환 | 직접 짠다 | `express.json()` 미들웨어를 달아야 한다 | 기본으로 한다 |
| 본문 크기 제한 | 직접 짠다 | `express.json()` 기본 100kb | 기본 1MiB |
| 깨진 JSON | 직접 잡는다 | 400 오류를 만들어 오류 처리 미들웨어로 넘긴다 | 400 |
| async 처리 함수의 오류 | 직접 잡는다 | 5부터 오류 처리 미들웨어로 넘긴다(4는 못 잡는다) | 500으로 답한다 |
| 주소 값·본문 검증 | 직접 짠다 | 없다(다른 라이브러리) | 경로별 JSON 스키마 |
| 요청 로그 | 직접 짠다 | 없다(다른 라이브러리) | 들어 있다. 기본은 꺼져 있고 `logger` 옵션으로 켠다 |
| 요청 전체를 받는 시간 제한 | Node.js 기본 300초 | Node.js 기본 300초 | 기본 없음(0) |

- 크기 제한 100kb와 1MiB는 설치한 패키지 소스와 문서로 확인한 기본값이다. 이 실험에서 경계값을 재지는 않았다. 실험에서는 그보다 훨씬 큰 2MiB와 50MiB만 보냈다.
- 시간 제한 기본값(300초, 0)은 실험에서 서버 객체의 값을 읽어 확인했다.

### 미들웨어와 플러그인

- Express의 미들웨어: `(req, res, next)` 함수를 등록한 순서대로 하나씩 부른다. 각 함수는 응답을 끝내거나 `next()`로 다음에 넘긴다. 인자가 4개인 `(err, req, res, next)` 함수는 오류 처리 미들웨어다. 앞에서 오류가 나면 그 뒤에 있는 오류 처리 미들웨어로 건너뛴다(문서: Express "Error Handling").
- Fastify의 플러그인: `app.register(함수)`로 묶음을 등록한다. 묶음 안에서 붙인 꾸밈(`decorate`, 앱 객체에 값이나 함수를 붙이는 것)과 훅(`addHook`, 요청마다 끼어드는 함수)은 그 묶음 안의 경로에만 적용된다. 바깥 묶음이 안을 들여다보지 못하게 막는 이 성질을 캡슐화라고 부른다(문서: Fastify "Encapsulation"). 묶음 밖에도 적용하려면 `fastify-plugin`으로 감싼다.

## 비교한 방식

모든 코드는 `lab/s04_http/`에 있다.

| 파일 | 계층 | 하는 일 |
|---|---|---|
| `src/library.ts` | 도메인 | 책 목록, 한 권 찾기, 대여 규칙(남은 권수가 0이면 대여 못 함). HTTP를 모른다 |
| `src/http-shared.ts` | 표현 | 세 서버가 같이 쓰는 손 검증(`parseBookId`, `readRentInput`)과 오류 모양 `{ error, message }` |
| `src/plain.ts` | 표현 | 방식 A. `node:http`만 쓴다. 순진한 판과 조심한 판 두 가지 |
| `src/express-app.ts` | 표현 | 방식 B. Express 5 |
| `src/fastify-app.ts` | 표현 | 방식 C. Fastify 5 |
| `cases/`, `experiment.mjs` | 실험 | 실험 스크립트와 처리량 측정 |

서버마다 요구사항의 세 주소에 실험용 주소 두 개를 더했다. `/books-db`는 DB를 20ms 기다리는 것을 흉내 내고(`setTimeout`), `/boom`은 async 처리 함수에서 일부러 오류를 던진다. 서버는 각자 도메인 객체(`Library`)를 하나씩 따로 만든다.

"세 서버가 같다"의 범위는 시험 `같은 요청에 같은 상태 코드와 오류 모양`이 확인하는 데까지다. 그 시험은 요청 12개에 대해 상태 코드가 같은지, 오류 응답에 `error` 글자 칸이 있는지만 본다. 오류 메시지 문장, 성공 응답의 본문, 머리글은 비교하지 않는다. 일부러 다르게 둔 곳과 다르게 나온 곳은 실험 3-1에 따로 적는다.

### 방식 A: `node:http`만으로 (`src/plain.ts`)

처음 짜면 흔히 나오는 "순진한 판"과, 빠뜨리기 쉬운 것들을 직접 챙긴 "조심한 판"을 함께 만들었다.

```ts
// 순진한 판: 본문 조각을 글자로 바꿔 이어 붙이고, JSON.parse 오류와 async 오류를 아무도 잡지 않는다
export function readBodyNaive(req) {
  return new Promise((resolve) => {
    let text = "";
    req.on("data", (chunk) => (text += chunk));   // 크기 제한이 없다. 조각마다 따로 글자로 바꾼다
    req.on("end", () => resolve(text));           // 연결이 중간에 끊기면 end가 오지 않는다
  });
}
parsed = JSON.parse(await readBodyNaive(req));    // 깨진 JSON이면 여기서 던진다
return createServer(handle);                       // async 함수를 그대로 넘긴다
```

순진한 판이 빠뜨린 것은 실험 1의 세 가지 말고도 두 가지가 더 있다. 시험(`test/body.test.ts`)으로 확인했다.

- 조각(바이트 묶음)마다 따로 글자로 바꾸므로, 한글 "가"의 3바이트가 두 조각에 걸치면 글자가 깨졌다.
- 본문을 다 받기 전에 연결이 끊기면 `end`가 오지 않아, 본문을 기다리는 Promise가 영영 끝나지 않는다(코드로 확인. 끝나지 않는 것을 시험으로 재지는 않았다).

조심한 판이 직접 더한 것은 다섯 가지다.

1. 본문 크기 제한(1MiB): `Content-Length`가 제한보다 크면 한 바이트도 읽지 않고 413이다. `Content-Length` 없이 조각으로 오는 본문(chunked 전송)은 받은 바이트를 세다가 넘는 순간 멈춘다(시험 `Content-Length 없이(chunked) 보낸 2MiB 본문도 413`).
2. 바이트를 모았다가 마지막에 한 번만 글자로 바꾼다. 깨진 JSON은 `try`로 잡아 400이다.
3. `Content-Type`은 미디어 유형만 대소문자 없이 비교해, `application/json`이 아니면 415다.
4. 처리 함수 전체를 `.catch()`로 감싸 500으로 답한다. 연결이 이미 끊겼으면 응답을 보내지 않고 정리만 한다.
5. `requestTimeout`(요청 전체를 받는 시간 제한)을 30초로 준다. 실험 1-3에서는 2초로 줄이고, 시간 초과를 확인하는 간격(`connectionsCheckingInterval`, 기본 30초)도 200ms로 줄였다.

### 방식 B: Express 5 (`src/express-app.ts`)

```ts
app.use(express.json());                              // 본문 읽기. 경로보다 먼저 등록해야 한다
app.get("/books/:id", (req, res) => { ... });          // 주소 값은 req.params.id (글자)
app.post("/rentals", (req, res) => { readRentInput(req.body) ... });
app.use((_req, res) => res.status(404).json(...));     // 어느 경로에도 안 맞으면
app.use((err, _req, res, _next) => { ... });           // 오류 처리 미들웨어: 맨 뒤
```

`express.json()`이 만든 오류는 `status`(400, 413)와 `type`(예: `entity.parse.failed`)을 가진다. 오류 처리 미들웨어에서 이 값을 보고 오류 모양을 맞췄다.

### 방식 C: Fastify 5 (`src/fastify-app.ts`)

```ts
app.get("/books/:id", {
  schema: {
    params: { type: "object", properties: { id: { type: "integer", minimum: 1 } }, required: ["id"] },
    response: { 200: bookSchema, 404: errorSchema },
  },
}, async (req, reply) => { ... });                     // req.params.id는 이미 정수
app.post("/rentals", { schema: { body: { ... bookId: { type: "integer", minimum: 1 } } } }, async (req, reply) => { ... });
app.setErrorHandler((err, _req, reply) => { ... });   // 검증 실패(err.validation), 413, 깨진 JSON의 모양을 맞춘다
```

경로에 스키마를 붙이면 Fastify가 주소 값과 본문을 검증한다. 응답 스키마를 붙인 경로와 상태 코드에서는 응답도 그 스키마에 맞춰 JSON으로 바꾼다. 이 실습에서는 책 주소들에만 응답 스키마를 붙였고 `/rentals`에는 붙이지 않았다. 본문 검증을 스키마가 하므로 손 검증 함수(`readRentInput`)는 쓰지 않았다.

### Spring MVC에서는

이 표는 Spring 문서 일부(아래 참고 자료)를 바탕으로 했다. Spring 코드를 돌려 확인하지는 않았다. Java와 Spring 학습 12–13단계에서 확인한다.

| 하는 일 | Express | Fastify | Spring MVC |
|---|---|---|---|
| 모든 요청 앞뒤에 끼우기 | 경로 앞에 등록한 미들웨어 | 훅(`onRequest` 등) | 서블릿 필터(`Filter`), 핸들러 인터셉터(`HandlerInterceptor`) |
| 오류를 한곳에서 응답으로 바꾸기 | 오류 처리 미들웨어(인자 4개) | `setErrorHandler` | `@ControllerAdvice`의 `@ExceptionHandler` |
| 일부 경로에만 적용 | 라우터(`express.Router`)에 붙인 미들웨어 | 플러그인 캡슐화 | 인터셉터의 경로 패턴, 컨트롤러별 `@ExceptionHandler` |
| 본문 검증 | 없음(다른 라이브러리) | JSON 스키마 | 본문 객체에 `@Valid`와 Bean Validation |
| 주소 값 검증 | 직접 | JSON 스키마 | 메서드 인자에 `@Min` 같은 제약을 붙이는 방식으로 안다(문서로 확인 못 함, 13단계에서 확인) |

Spring 문서는 인터셉터에 대해 두 가지를 적는다. `@ResponseBody` 메서드는 `postHandle` 전에 이미 응답을 써 버려서 머리글을 더하기에 늦다. 그리고 경로 매칭이 어긋날 수 있어 인터셉터를 보안 계층으로 쓰기에 알맞지 않다(문서: Spring "Interception").

### NestJS와 이어지는 곳

2부에서 쓸 NestJS는 직접 HTTP를 처리하지 않고, 아래에 HTTP 플랫폼 하나를 깔고 그 위에서 돈다. NestJS 공식 문서(12.6.3 기준)는 이렇게 적는다.

- 기본은 Express(`@nestjs/platform-express`)이고, 따로 설정할 것이 없다.
- Fastify(`@nestjs/platform-fastify`)와 `node:http`를 바로 쓰는 NodeAdapter(`@nestjs/platform-node`)도 고를 수 있다.
- NodeAdapter는 12.3부터 권장하고, 13부터 기본이 된다고 적혀 있다.

NestJS는 본문 읽기를 직접 등록하고, 오류 응답도 자체 예외 필터로 만든다. 그래서 이 단계에서 본 동작 가운데 무엇이 NestJS에서도 그대로 나타나는지는 알 수 없다. 본문 제한과 시간 제한 기본값은 밑에 깔린 플랫폼을 따를 것 같다(추측: 8단계에서 확인한다).

## 실험 전 내 예상 (직접 쓰기)

아래 실험 결과를 보기 전에 예상을 적는다. 틀려도 된다. 틀린 곳이 이 단계에서 배울 곳이다.

| 실험 | 내 예상 | 맞았나 |
|---|---|---|
| 1-1. 50MiB 본문을 보내면 네 서버(순진한 판, 조심한 판, Express, Fastify)는 각각 무엇을 답하고, 메모리를 얼마나 쓰는가? | | |
| 1-2. 순진한 판에 깨진 JSON을 보내거나 async 오류가 나면 어떻게 되는가? | | |
| 1-3. 본문이나 머리글을 0.2초에 1바이트씩 보내는 클라이언트를 각 서버는 언제 끊는가? | | |
| 2-1. Express에서 오류 처리 미들웨어를 경로보다 앞에 두면 어떤 응답이 나가는가? | | |
| 2-2. Express 4와 5에서 async 처리 함수가 던진 오류는 어디로 가는가? | | |
| 3-1. 본문 `{"bookId":"3"}`(글자 3)과 주소 `/books/01`을 세 서버는 받는가? | | |
| 4. 바로 답하는 주소와 20ms 기다리는 주소에서 세 서버의 초당 처리 수는 얼마나 차이 나는가? | | |

## 실험

- 환경: Node.js v24.22.1, Express 5.3.0(비교용 Express 4.22.3), Fastify 5.12.8, autocannon 9.0.0, 13th Gen Intel Core i5-1340P(논리 CPU 16개), 메모리 32GB, Windows 11. 다른 프로그램이 함께 도는 개발용 노트북이다.
- 실행한 명령(PowerShell). 실행 전에 `127.0.0.1:8140` 포트가 비어 있어야 한다(실험 4가 쓰고, 실험 스크립트가 맨 처음에 비어 있는지 확인한다). 전체가 약 3분 걸린다.

```
cd node-next/lab/s04_http
npm.cmd ci
npm.cmd test                 # tsc로 타입 검사를 한 뒤 시험 15개 실행
npm.cmd run experiment       # 결과는 results.txt
```

- 실험 스크립트는 결과가 기준을 벗어나거나 명령 실행이 실패하면 `results.txt`를 쓰지 않고 실패로 끝난다. 그때 폴더에 남은 `results.txt`는 이전 실행의 결과다. 맨 위의 실행 시각으로 구분한다.
- 서버가 "예상한 오류로 죽었는지"는 종료 코드 1, 신호로 끝나지 않음, 결과 줄을 못 찍음, 표준 오류의 첫 오류가 예상한 그 오류인지까지 모두 맞아야 통과로 본다.
- Express 4는 `express4`라는 다른 이름으로 함께 설치했다(`npm:express@4`). 실험 2-2에서만 쓴다.

### 실험 1-1. 50MiB 본문 (`cases/big_body.ts`)

`{"bookId":1,"pad":"xxxx…"}` 모양의 올바른 JSON 50MiB를 `Content-Length`를 붙여 `POST /rentals`로 보냈다. 3번 돌린 중앙값이다.

읽는 법은 다음과 같다.

- 메모리: 서버와 보내는 쪽이 같은 프로세스에 있다. 실험 전보다 늘어난 양을 2ms마다 읽어 가장 컸던 값을 적었다. 그래서 서버만 쓴 양이 아니고, 2ms 사이의 순간 최대는 놓칠 수 있다.
- RSS는 운영체제가 이 프로세스에 내준 실제 메모리 전체다. 힙은 그중 JavaScript 객체와 글자가 사는 곳이다.
- 보내는 쪽이 쓴 양: 보내는 쪽이 소켓에 넘긴 양이다. 서버가 받은 양이 아니다. 보내는 쪽은 64KiB 조각 하나를 되풀이해 써서 본문 전체를 메모리에 들지 않는다.

| 서버 | 보내는 쪽이 받은 것 | 걸린 시간 | 보내는 쪽이 쓴 양 | RSS 증가 | 힙 증가 |
|---|---|---|---|---|---|
| 순진한 판 | 201(대여 성공) | 157ms | 50MiB | 225.8MiB | 148.9MiB |
| 조심한 판 | 응답 없이 연결 끊김(`ECONNRESET`) | 11ms | 2.3MiB | 2MiB | 0.5MiB |
| Express | 413 | 78ms | 50MiB | 20.7MiB | 1.9MiB |
| Fastify | 응답 없이 연결 끊김(`ECONNRESET`) | 13ms | 2.3MiB | 2.2MiB | 0.5MiB |

같은 실험을 2MiB 본문으로 하면 조심한 판, Express, Fastify 모두 보내는 쪽이 413을 받았다.

### 실험 1-2. 깨진 JSON과 async 오류 (`cases/pitfall_crash.ts`)

서버를 별도 프로세스로 띄우고, 요청 하나를 보낸 뒤 책 목록을 한 번 더 보냈다.

| 서버 | 깨진 JSON `{"bookId":1` | `/boom`(async 함수가 던짐) |
|---|---|---|
| 순진한 판 | 응답 전에 프로세스가 끝남(종료 코드 1, `SyntaxError`) | 응답 전에 프로세스가 끝남(종료 코드 1, 던진 오류) |
| 조심한 판 | 400, 다음 요청 200 | 500, 다음 요청 200 |

Express와 Fastify도 같은 두 요청에 400과 500으로 답했다(시험으로 확인).

### 실험 1-3. 느린 클라이언트 (`cases/slow_client.ts`)

연결을 열고 0.2초에 1바이트씩 보냈다. 6초까지 지켜봤다.

- 본문을 느리게: 머리글을 다 보낸 뒤 본문 100바이트를 느리게 보낸다.
- 머리글을 느리게: 머리글이 끝나지 않게 한 글자씩 보낸다.
- 머리글을 보내다 멈춤: 머리글 앞부분만 보내고 더 쓰지 않는다. 서버가 보낸 응답을 읽을 수 있는지 보려고 조심한 판에만 했다.

조심한 판만 `requestTimeout`과 `headersTimeout`을 둘 다 2,000ms로 줬다. 나머지는 기본값이고, 6초 뒤에 무슨 일이 생기는지는 보지 않았다.

| 서버 | `requestTimeout` | `headersTimeout` | 본문을 느리게 | 머리글을 느리게 |
|---|---|---|---|---|
| 순진한 판(`node:http` 기본값) | 300,000ms | 60,000ms | 6초 동안 그대로 | 6초 동안 그대로 |
| 조심한 판 | 2,000ms | 2,000ms | 2,030ms에 응답 없이 끊김 | 2,058ms에 응답 없이 끊김 |
| Express(`app.listen`) | 300,000ms | 60,000ms | 6초 동안 그대로 | 6초 동안 그대로 |
| Fastify | 0(제한 없음) | 60,000ms | 6초 동안 그대로 | 6초 동안 그대로 |

조심한 판의 나머지 기록이다.

- 본문을 느리게: 보내는 쪽 소켓 오류는 `ECONNRESET`이었다. 서버 로그에는 "연결이 끊겨 처리를 멈춤: POST /rentals"가 남았다.
- 머리글을 느리게: 보내는 쪽 소켓 오류는 `ECONNRESET`이었다.
- 머리글을 보내다 멈춤: 2,057ms에 `408` 응답을 받은 뒤 끊겼다.

### 실험 2-1. Express 미들웨어 순서 (`cases/express_order.ts`)

| 등록 순서 | 결과 |
|---|---|
| 기록 미들웨어 → 경로 | 기록 미들웨어 1번 실행 |
| 경로 → 기록 미들웨어 | 0번 실행(경로가 응답을 끝냈다) |
| 경로 → 오류 처리 미들웨어 | 500, `application/json`, `{"error":"internal"}` |
| 오류 처리 미들웨어 → 경로(개발 모드) | 500, `text/html`, 응답에 코드 파일 경로와 줄 번호가 보임 |
| 같은 잘못, 운영 모드(`env=production`) | 500, `text/html`, 코드 위치는 보이지 않음 |
| 경로 → `express.json()` | 200, 경로에서 `req.body`가 `undefined` |

### 실험 2-2. async 처리 함수의 오류 (`cases/express_async.ts`)

| 버전 | 동기 함수가 던짐 | async 함수가 던짐 |
|---|---|---|
| Express 5.3.0 | 500, 오류 처리 미들웨어가 잡음 | 500, 오류 처리 미들웨어가 잡음 |
| Express 4.22.3 | 500, 오류 처리 미들웨어가 잡음 | 응답 전에 프로세스가 끝남(종료 코드 1, 던진 오류) |

### 실험 3-1. 세 서버가 다르게 답하는 요청 (`cases/compare.ts`)

| 요청 | 조심한 판 | Express | Fastify |
|---|---|---|---|
| 본문 `{"bookId":"3"}`(글자 3) | 400 | 400 | 201(3번 책 대여됨) |
| `GET /books/01` | 400 | 400 | 200(1번 책) |
| `Content-Type: text/plain` | 415 | 400(`req.body`가 비어 있음) | 400(`body must be object`) |
| `GET /books/abc` | 400(내 메시지) | 400(내 메시지) | 400(`params/id must be integer`) |
| 본문 없이 `POST`(`application/json`) | 400 깨진 JSON | 400 bookId 없음 | 400 깨진 JSON |
| `GET /rentals`(메서드가 틀림) | 405, `Allow: POST` | 404 | 404 |

### 실험 3-2, 3-3. Fastify 플러그인과 로그 (`cases/fastify_plugin.ts`)

플러그인 하나가 꾸밈(`rentalRule`)과 훅(응답에 `x-rentals-hook` 머리글을 다는 `onRequest`)을 붙인다.

| 등록 방법 | 플러그인 안의 경로 | 플러그인 밖의 경로 |
|---|---|---|
| `app.register(plugin)` | 꾸밈 보임, 훅 돎 | 꾸밈 안 보임, 훅 안 돎 |
| `app.register(fp(plugin))` | 꾸밈 보임, 훅 돎 | 꾸밈 보임, 훅 돎 |

`logger`를 켜면 요청 하나에 JSON 로그 두 줄(`incoming request`, `request completed`)이 나왔다. 칸은 `reqId`(요청 번호), `req`, `res`, `responseTime`, `level`, `time` 등이다.

### 실험 4. 처리량 (`cases/bench.ts`)

서버를 별도 프로세스로 띄우고, autocannon(부하를 거는 도구)으로 연결 50개를 열어 5초 동안 요청을 보냈다.

- 주소마다 1초씩 데운 뒤 쟀다. 3회 돌렸고, 회차마다 서버를 띄우는 순서를 한 칸씩 돌렸다.
- 응답 시간 칸의 "중앙값"은 요청의 절반이 이 시간 안에 끝났다는 뜻이다. "99번째"는 요청 100개 중 약 99개가 이 시간 안에 끝났다는 뜻이다. 각각 회차마다 autocannon이 낸 값을 세 회차에 걸쳐 다시 중앙값으로 고른 것이다.
- 서버와 autocannon이 같은 컴퓨터의 CPU를 나눠 쓴다.

| 서버 | `/books`(바로 답함) 초당 처리 수 | 응답 시간 중앙값, 99번째 | `/books-db`(20ms 기다림) 초당 처리 수 | 응답 시간 중앙값, 99번째 |
|---|---|---|---|---|
| 조심한 판 | 47,702(회차별 43,696, 47,702, 48,541) | 0ms, 2ms | 1,600(회차별 1,562, 1,600, 1,600) | 31ms, 46ms |
| Express | 30,702(회차별 31,096, 30,555, 30,702) | 1ms, 3ms | 1,538(회차별 1,521, 1,548, 1,538) | 31ms, 46ms |
| Fastify | 47,062(회차별 47,062, 47,158, 45,770) | 0ms, 2ms | 1,600(회차별 1,571, 1,600, 1,600) | 31ms, 40ms |

`/books`에서 가장 많이 처리한 서버는 가장 적게 처리한 서버의 1.55배를 처리했다. `/books-db`는 1.04배였다. 오류는 모두 0건이었다.

이 실험 스크립트를 고치기 전에 한 번 돌렸을 때(회차 순서를 돌리지 않았고 `/books`만 데웠다. 그 결과는 `results.txt`에 남아 있지 않다)는 `/books`가 조심한 판 30,712, Express 20,068, Fastify 30,334였다. 절대값은 실행마다 크게 달랐고, Express가 다른 둘보다 적다는 방향과 비(1.53배)는 비슷했다.

## 결과 해석

### 실험 1: 직접 짜면 빠뜨리는 것은 "이상한 요청" 쪽이다

순진한 판은 정상 요청에는 문제없이 답한다. 문제는 이상한 요청에서 드러났다.

- 크기 제한이 없으니 50MiB를 모두 메모리에 모았고, 힙이 148.9MiB 늘었다. 글자를 이어 붙이고 JSON으로 바꾸는 동안 사본이 여러 벌 생기기 때문으로 보인다(추측). 이런 요청이 동시에 여러 개 오면 메모리가 모자랄 것이다(추측: 동시에 보내 보지는 않았다). [API 13단계](../api/13-security.md)에서 본 "자원 소비 제한 없음"이 그대로 생긴다.
- 깨진 JSON 하나, async 오류 하나로 프로세스 전체가 끝났다. `JSON.parse`가 던진 오류는 `await` 뒤에서 났으므로 거절된 Promise가 된다. `node:http`는 처리 함수가 돌려준 Promise를 보지 않는다. 아무도 처리하지 않은 거절을 만난 Node.js가 이번 실행에서는 프로세스를 종료 코드 1로 끝냈다(직접 확인). 이 동작은 Node.js 실행 옵션(`--unhandled-rejections`)이나 `process.on("unhandledRejection")` 처리기로 바꿀 수 있다고 알려져 있다(문서로 확인 못 함). 이 서버가 다른 사람의 요청도 처리하고 있었다면 그 요청도 모두 끊긴다.
- 느린 클라이언트를 6초 동안 그대로 두었다. Node.js 기본값은 요청 전체 300초, 머리글 60초다. 연결 하나를 아주 느리게 오래 붙잡는 클라이언트가 많아지면 서버의 연결이 바닥날 것이다(추측).

조심한 판은 직접 더한 다섯 가지로 이 경우들을 막았다. 코드 양은 순진한 판보다 꽤 늘었다(`src/plain.ts`의 `readBodyLimited`, `isJsonContentType`, 감싸는 `.catch`). 이 코드를 서비스마다 다시 짜고 시험하는 대신 맡기는 것이 프레임워크다.

### 실험 1-1: 큰 본문을 거절하는 두 가지 방법

조심한 판과 Fastify는 `Content-Length`를 보고 한 바이트도 읽지 않은 채 413을 정하고 연결을 닫는다(조심한 판은 내 코드, Fastify는 설치한 소스 `lib/content-type-parser.js`에서 확인). 그런데 보내는 쪽은 아직 본문을 쓰는 중이었다. 이번 50MiB 실행에서는 보내는 쪽이 응답을 받지 못하고 연결 오류(`ECONNRESET`)를 기록했다. 본문이 작은 2MiB일 때는 413을 받았다. 추측: 서버가 받지 않은 데이터가 남은 채 연결을 닫으면 운영체제가 연결을 강제로 끊고, 그 바람에 보내는 쪽이 이미 와 있던 응답을 읽지 못한다.

Express(`express.json()` 안의 body-parser)는 413을 정한 뒤에도 남은 본문을 끝까지 읽어서 버린다(설치한 소스 `body-parser/lib/read.js`의 "read off entire request"). 이번 실행에서는 보내는 쪽이 50MiB를 모두 보낸 뒤 413을 받았다. 메모리는 쌓지 않아 힙은 1.9MiB만 늘었다. 대신 그만큼 네트워크와 시간을 썼다.

어느 쪽이든 큰 본문을 메모리에 쌓지는 않았다. 차이는 "보내는 쪽이 413을 받을 가능성을 높이느냐"와 "서버가 쓸데없는 본문을 받지 않느냐" 사이의 선택이다. 이 실험은 길이를 미리 알리는 ASCII JSON만 보냈다. `Content-Length` 없이 오는 큰 본문은 조심한 판의 시험(2MiB, 413)으로만 확인했다.

### 실험 1-3: 시간 제한 기본값이 프레임워크마다 다르다

Express는 `app.listen`이 `node:http` 서버를 그대로 만들어서 Node.js 기본값(300초)을 물려받았다. Fastify는 `requestTimeout` 기본값을 0(제한 없음)으로 둔다. Node.js 문서와 Fastify 문서는 둘 다, 앞에 리버스 프록시 없이 배포한다면 0이 아닌 값(예: 120초)을 주라고 적는다(문서: Node.js `server.requestTimeout`, Fastify "Server").

조심한 판처럼 2초로 주면 2초 남짓에 끊었다. 짧은 제한을 시험하려면 `connectionsCheckingInterval`(기본 30초)도 함께 줄여야 했다. 이 값마다 시간 초과를 확인하기 때문이다.

끊는 모습은 경우마다 달랐다.

- 머리글을 받는 중에 시간이 다 되면, Node.js 문서대로 서버가 408을 보내고 연결을 닫았다. 클라이언트가 쓰기를 멈춘 경우에는 그 408을 받았다. 계속 쓰는 중이면 이번 실행에서는 연결 오류만 받았다. 추측: 실험 1-1의 큰 본문과 같은 이유다.
- 머리글을 다 받아 처리 함수가 본문을 읽던 중이면, 연결이 끊기면서 본문 읽기가 실패로 끝났다. 조심한 판은 이 경우를 따로 알아보고 응답을 보내지 않았다(서버 로그로 확인).

[API 13단계](../api/13-security.md)는 본문 전체를 받는 시간 상한을 앱에 두지 않고 앞단 프록시에서 정했다. 그래도 서버의 기본값을 알고 있어야 프록시 없이 띄운 서버에서 사고가 나지 않는다.

### 실험 2: Express는 순서와 버전을 지켜야 한다

Express는 등록 순서가 곧 실행 순서다. 오류 처리 미들웨어를 경로보다 앞에 두면 그 뒤의 오류를 받지 못하고, Express의 기본 오류 처리기가 HTML로 답했다. 개발 모드(`NODE_ENV`가 `production`이 아님)에서는 그 HTML에 코드 파일 경로와 줄 번호까지 들어갔다. 운영 서버를 `NODE_ENV=production` 없이 띄우면 이 정보가 밖에 보인다.

Express 4는 async 처리 함수의 오류를 잡지 못해 프로세스가 끝났다. Express 5는 처리 함수가 돌려준 Promise가 거절되면 `next(오류)`를 대신 부른다(문서: Express "Error Handling", 설치한 소스 `router/lib/layer.js`). Express 4 코드에서 처리 함수마다 `try/catch`를 두거나 감싸는 도우미를 쓰는 것은 이 빈틈 때문이다(추측: 그런 코드를 따로 확인하지는 않았다).

### 실험 3: Fastify는 스키마로 많이 해 주지만, 기본 설정을 알고 써야 한다

Fastify는 스키마 하나로 주소 값을 정수로 바꾸고, 범위를 검사하고, 오류 메시지까지 만들었다. 대신 기본 설정이 값의 타입을 스키마에 맞춰 바꾼다(Ajv라는 검증 도구의 `coerceTypes: 'array'` 설정). 그래서 본문의 글자 `"3"`도 정수 3으로 바꿔 대여까지 했고, 주소의 `01`도 1번 책으로 받았다. Fastify 문서도 이 설정을 "프로젝트 요구에 맞는지 확인하라"고 적는다(문서: Fastify "Validation and Serialization"). 주소 값처럼 원래 글자인 곳에서는 편하지만, JSON 본문에서는 쓰는 쪽의 실수를 숨긴다.

메서드가 틀린 요청(`GET /rentals`)에는 조심한 판만 405와 `Allow`로 답했다. Express와 Fastify는 맞는 경로가 없을 때와 같은 404였다. 405를 주려면 둘 다 따로 처리를 더해야 한다.

플러그인은 기본으로 캡슐화되어, 대여 묶음의 훅이 책 목록 경로에는 돌지 않았다. 공통으로 쓸 것(DB 연결 같은 것)은 `fastify-plugin`으로 감싸야 밖에서도 보인다.

로그는 켜기만 하면 요청 번호와 걸린 시간이 JSON으로 나왔다. [API 12단계](../api/12-tests-logging.md)에서 직접 붙인 요청 번호(`request_id`)와 JSON 로그를 옵션 하나로 얻는 셈이다. 다만 Fastify의 기본 요청 번호는 서버 안에서 매기는 번호다. 밖에서 온 `X-Request-ID`를 그대로 쓰려면 `requestIdHeader`를 따로 설정해야 한다(문서: Fastify "Server", 기본값 `false`).

### 실험 4: 기다리는 시간이 길면 프레임워크 차이가 묻힌다

바로 답하는 `/books`에서는 조심한 판과 Fastify가 Express의 약 1.5배를 처리했다(47,702와 47,062 대 30,702). 하지만 이것은 처리 함수가 하는 일이 거의 없을 때의 차이다. 20ms를 기다리는 `/books-db`에서는 세 서버가 초당 1,538–1,600건으로 1.04배 안에 들었다.

연결 50개가 각각 20ms씩 기다리면 이론상 초당 2,500건이 한계다. 실제로는 1,600건 정도였고, 응답 시간 중앙값은 31ms였다. 20ms 타이머가 Windows에서 실제로는 더 늦게 깨어나서일 것이다(추측: 서버 안에서 기다린 시간을 따로 재지는 않았다).

이 결과로 말할 수 있는 것은 "요청마다 20ms를 기다리는 이 설정에서는 차이가 1.04배였다"까지다. 실제 서비스의 요청은 대부분 DB나 다른 서비스를 기다리므로, 프레임워크의 처리량 차이가 서버를 고르는 기준이 되는 일은 드물 것이다(추측: 실제 DB를 붙여 재지는 않았다).

같은 서버의 처리량이 실행마다 크게 달랐다(조심한 판 `/books`가 이번 실행 47,702, 앞선 실행 30,712). 같은 컴퓨터에서 autocannon과 서버가 CPU를 나눠 쓰고 다른 프로그램도 돌았기 때문으로 보인다(추측). 그래서 "Express가 다른 둘보다 적게 처리했다"는 두 번 모두 같았지만, Fastify와 조심한 판의 순서는 가릴 수 없다.

## 얻는 것과 포기하는 것

| 선택 | 얻는 것 | 포기하는 것 | 맞는 상황 | 근거 종류 |
|---|---|---|---|---|
| `node:http`만 | ① 의존 패키지가 없다<br>② 무엇이 일어나는지 다 보인다 | 본문 크기 제한, JSON 오류, async 오류, 시간 제한, 글자 변환, 검증, 로그를 모두 직접 짜고 시험해야 한다. 하나만 빠뜨려도 실험 1처럼 프로세스가 끝나거나 메모리를 크게 쓴다 | 주소가 한두 개인 내부 도구, 상태 확인 주소, 학습 | 직접 확인(실험 1, 시험) |
| Express 5 | ① NestJS 기본 플랫폼이다(문서)<br>② 5부터 async 오류를 잡는다(직접 확인)<br>③ 자료와 미들웨어가 많다(추측) | ① 등록 순서를 틀리면 오류가 HTML로 나가고, 개발 모드면 코드 위치가 보인다<br>② 검증과 로그는 다른 라이브러리를 골라야 한다<br>③ 바로 답하는 주소의 처리량이 다른 둘의 약 3분의 2였다 | 기존 Express 코드와 미들웨어를 쓰는 서비스, NestJS 기본 설정 | 직접 확인(실험 2, 4), 문서, 추측 |
| Express 4 | 기존 코드를 고치지 않고 돌린다(추측) | async 오류를 잡지 못한다. 처리 함수마다 감싸야 한다 | 고치기 전의 기존 서비스만 | 직접 확인(실험 2-2), 추측 |
| Fastify 5 | ① 스키마로 검증과 응답 변환을 한다<br>② 본문 1MiB 제한과 깨진 JSON 400이 기본이다<br>③ 로그가 들어 있어 옵션으로 켠다<br>④ 플러그인 캡슐화로 묶음끼리 섞이지 않는다 | ① 기본으로 타입을 바꿔 맞춰 글자 `"3"`과 `01`을 받는다<br>② `requestTimeout` 기본이 0이다<br>③ 캡슐화를 모르면 "왜 꾸밈이 안 보이지"에서 막힌다 | 새로 만드는 Node.js API 서버 | 직접 확인(실험 1, 3), 문서 |

## 실제 사례

- 이 단계는 프레임워크 기본기라서 회사 사례를 따로 찾지 않았다. 본문 크기 제한과, 본문을 아주 느리게 보내는 요청(slowloris)은 [API 13단계](../api/13-security.md)에서 다뤘다.

## 할 수 있어야 하는 일 확인 (직접 쓰기)

- [ ] `node:http`만으로 본문을 읽는 서버를 짜고, 크기 제한·깨진 JSON·async 오류·시간 제한·글자 변환 중 무엇을 빠뜨렸는지 스스로 점검할 수 있다.
- [ ] Express에서 미들웨어와 오류 처리 미들웨어를 어디에 등록해야 하는지, 틀리면 무슨 일이 생기는지 말할 수 있다.
- [ ] Express 4와 5가 async 오류를 다르게 처리한다는 것을 보이고, 기존 코드를 볼 때 무엇을 확인할지 말할 수 있다.
- [ ] Fastify에서 스키마로 주소 값과 본문을 검증하고, 기본 타입 바꾸기 설정이 어떤 요청을 통과시키는지 설명할 수 있다.
- [ ] 세 서버의 본문 크기 제한과 요청 시간 제한 기본값을 말하고, 운영에 올릴 때 바꿀 값을 고를 수 있다.
- [ ] "Fastify가 Express보다 빠르다"는 말을 들었을 때, 언제 차이가 드러나고 언제 묻히는지 숫자로 설명할 수 있다.

## 아직 모르는 것

- 큰 본문을 일찍 거절할 때 보내는 쪽이 413 대신 연결 오류를 받는 이유는 짐작만 했다(운영체제의 연결 강제 종료). 리눅스에서도 같은지는 확인하지 않았다.
- 순진한 판에서 50MiB 본문 하나가 힙을 148.9MiB 늘린 내역(글자 이어 붙이기, `JSON.parse` 결과, 쓰레기 수거 시점)은 나누어 재지 않았다. 18단계(메모리)에서 다시 본다.
- 아무도 처리하지 않은 Promise 거절을 Node.js가 어떻게 다루는지 바꾸는 실행 옵션은 문서로 확인하지 못했다.
- Fastify의 타입 바꾸기를 본문에서만 끄는 설정은 해 보지 않았다. 5단계에서 Zod로 검증을 옮길 때 함께 정한다.
- Spring MVC의 필터, 인터셉터, `@ControllerAdvice` 대응은 문서로만 적었다. Java와 Spring 학습 12–13단계에서 코드로 확인한다.
- NestJS가 아래 플랫폼의 본문 제한과 시간 제한 기본값을 그대로 쓰는지는 8단계에서 확인한다.
- 처리량은 같은 컴퓨터에서 잰 값이라 실행마다 크게 흔들렸다. 서버와 부하 도구를 나눈 측정은 19단계(Spring과 Node.js 부하 비교)에서 한다.

## 참고 답

> Q5: 새 API 서버는 Fastify나 Express 5로 시작한다. `node:http`만으로도 서버는 돌지만, 이상한 요청을 처리하는 코드를 모두 직접 짜야 한다. 실제로 처음 짠 서버는 50MiB 본문을 다 받아 힙을 148.9MiB 늘렸고, 깨진 JSON 하나와 async 오류 하나에 프로세스가 끝났다. 조각 경계에 걸친 한글도 깨뜨렸다(직접 확인).
>
> 프레임워크가 대신 해 주는 일은 다음과 같다. 주소 나누기, 본문 읽기와 크기 제한(기본값 Express 100kb, Fastify 1MiB, 문서와 소스로 확인), 깨진 JSON을 400으로 바꾸기, async 오류를 한곳에서 500으로 바꾸기(Express는 5부터)다. Fastify는 검증도 스키마로 하고, 로그도 옵션 하나로 켠다(직접 확인).
>
> 대신 기본값은 알고 써야 한다. Express는 오류 처리 미들웨어를 맨 뒤에 둬야 한다. 앞에 두면 개발 모드에서 코드 위치가 담긴 HTML이 나갔다. Fastify는 요청 시간 제한이 기본으로 없고, 본문의 글자 `"3"`과 주소의 `01`을 정수로 바꿔 받았다(직접 확인).
>
> 처리량은 이 실험에서 고르는 기준이 되지 못했다. 바로 답하는 주소에서는 다른 둘이 Express의 약 1.5배를 처리했지만, 20ms를 기다리는 주소에서는 세 서버가 1.04배 안에 들었다(직접 확인). 2부의 NestJS는 기본으로 Express 위에서 돌고, Fastify로 바꿀 수 있다(문서).

## 참고 자료

- Express, Error Handling(오류 처리 미들웨어는 다른 `app.use()`와 경로 뒤에 둔다, Promise를 돌려주는 처리 함수는 거절되면 `next(value)`를 부른다): https://expressjs.com/en/guide/error-handling.html
- body-parser 2.x 소스(설치한 것): `lib/utils.js`(JSON 기본 제한 102,400바이트, "100kb default"), `lib/read.js`(오류 뒤 남은 본문을 끝까지 읽어 버림)
- router 2.x 소스(Express 5가 쓰는 것, 설치한 것): `lib/layer.js`(처리 함수가 돌려준 Promise가 거절되면 `next(error)`)
- Fastify 5.12.8 문서(설치한 패키지의 `docs/Reference/`): Server.md(`bodyLimit` 기본 1MiB, `requestTimeout` 기본 0과 0이 아닌 값을 주라는 권고, `requestIdHeader` 기본 `false`, `logger`), Encapsulation.md, Validation-and-Serialization.md(`coerceTypes: 'array'`), ContentTypeParser.md(`application/json`과 `text/plain`을 기본으로 읽음). 같은 내용: https://github.com/fastify/fastify/tree/v5.12.8/docs/Reference
- Fastify 5.12.8 소스(설치한 것): `lib/content-type-parser.js`(`Content-Length`가 제한보다 크면 읽지 않고 413)
- Node.js 24 HTTP 문서, `server.requestTimeout`(기본 300,000ms, 시간이 다 되면 408을 보내고 연결을 닫음, 리버스 프록시 없이 배포하면 0이 아닌 값을 주라는 권고): https://nodejs.org/docs/latest-v24.x/api/http.html#serverrequesttimeout
- NestJS, First steps(Platform 절: 기본은 `@nestjs/platform-express`, Fastify와 NodeAdapter, NodeAdapter는 12.3부터 권장하고 13부터 기본): https://docs.nestjs.com/first-steps
- Spring Framework, Interception(`preHandle`, `postHandle`, `afterCompletion`, 보안 계층으로 알맞지 않음): https://docs.spring.io/spring-framework/reference/web/webmvc/mvc-servlet/handlermapping-interceptor.html
- Spring Framework, Controller Advice(`@ControllerAdvice`의 `@ExceptionHandler`가 모든 컨트롤러에 적용): https://docs.spring.io/spring-framework/reference/web/webmvc/mvc-controller/ann-advice.html
