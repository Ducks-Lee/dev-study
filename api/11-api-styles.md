# 11. 다른 API 방식과 비교

1부(기본 설계)의 열한 번째 단계다. 지금까지는 자원마다 주소를 두는 방식(REST)만 썼다. 이 단계는 앱 화면 하나를 그리는 데 필요한 데이터를 세 가지 방식(REST, GraphQL, gRPC)으로 같은 조건에서 가져와 비교한다. 비교하는 것은 요청 수, 주고받는 바이트, 걸린 시간, 그리고 방식마다 새로 생기는 일(GraphQL의 비싼 쿼리, gRPC의 마감 시각과 브라우저 문제)이다.

여기서 "같은 조건"은 같은 예제 데이터, 같은 화면, 같은 PC라는 뜻이다. 방식마다 서버 안의 처리(SQL 문 수, 프레임워크)와 전송(REST와 GraphQL은 HTTP/1.1과 JSON, gRPC는 HTTP/2와 protobuf)이 다르고, 실험의 숫자에는 이 차이가 함께 들어 있다.

## 이 단계가 답하는 질문

- Q15. 이 API는 REST가 맞는가, GraphQL이나 gRPC가 맞는가?

## 한 줄 답 (직접 쓰기)

> *(아래 실험과 해석을 읽은 뒤, 질문에 대한 답을 내 말로 한두 문장 쓴다. 다 쓴 뒤 맨 아래 "참고 답"과 비교한다.)*

## 예제 서비스에 들어온 요구사항

- 요구사항: 앱의 회원 홈 화면 하나에 네 가지를 한 번에 보여 준다.
  1. 내 이름
  2. 반납하지 않은 대여 목록(책 제목, 저자 이름, 반납 예정일, 연체일)
  3. 연체료 합계
  4. 추천 책(제목, 저자 이름)
- 지금 코드(10단계까지)와 다른 점
  - 10단계의 회원 대여 목록 응답에는 책 제목이 이미 들어 있고, 책의 저자는 문자열 필드 하나다. 저자 주소, 연체료 합계 주소, 추천 주소는 없다.
  - 이 단계는 비교를 위해 저자, 연체료 합계, 추천을 각각 자원 주소로 둔 작은 서비스를 새로 만들었다(아래 "예제 코드의 구성").
- 자원 주소만 있을 때 불편한 점
  - 앱은 회원, 대여 목록, 책, 저자, 연체료, 추천을 각각 요청해야 한다. 책과 저자는 앞 응답을 받아야 번호를 안다. 그래서 요청을 모두 한꺼번에 보낼 수도 없다.
  - 자원 주소는 여러 화면이 함께 쓰므로, 이 화면에 필요 없는 필드(대여일, 재고 수 등)까지 온다.
- 이 단계에서 정하는 것
  - 화면 하나를 위해 주소를 하나 더 만들지(화면 전용 묶음 주소), 클라이언트가 고르게 할지(GraphQL), 다른 통신 방식을 쓸지(gRPC)
  - 고른 방식이 새로 만드는 위험(비싼 쿼리, 권한 빈틈, 캐시, 오류 모양, 스키마 바꾸기)을 어떻게 막을지

## 개념 정리

### 세 방식이 정하는 것

세 방식 모두 HTTP 위에서 돈다. 다른 점은 "누가 응답 모양을 정하는가"와 "무엇을 약속(계약)으로 삼는가"다.

| 항목 | REST | GraphQL | gRPC |
|---|---|---|---|
| 요청 단위 | 자원 주소 + HTTP 메서드 | 주소 하나(`/graphql`)에 쿼리 문서 | 서비스의 메서드 호출 |
| 응답 모양을 정하는 쪽 | 서버(주소마다 고정) | 클라이언트(쿼리에 적은 필드만) | 서버(`.proto`의 메시지) |
| 계약 문서 | OpenAPI(8단계) | 스키마(타입과 필드) | `.proto` 파일 |
| 본문 형식 | 주로 JSON | JSON | protobuf(바이너리) |
| 전송 | HTTP/1.1 또는 HTTP/2 | 주로 HTTP `POST`(조회는 `GET`도 가능) | HTTP/2만 |
| HTTP 캐시 | 그대로 쓴다(9단계) | `POST`면 쓰기 어렵다. 저장해 둔 쿼리를 `GET`으로 부르면 쓸 수 있다 | 쓰지 않는다 |
| 오류 | 상태 코드 + 문제 상세(3단계, RFC 9457) | 대개 200 + 본문의 `errors` | gRPC 상태 코드(`grpc-status`) |
| 브라우저에서 | 그대로 | 그대로 | 그대로는 안 된다. gRPC-Web과 중계 서버가 필요하다 |

(근거: 문서. GraphQL over HTTP 초안, grpc.io 문서. 아래 "참고 자료")

### 화면 하나에 요청 여러 번: 과다 조회와 부족 조회

자원 주소 하나는 여러 화면이 함께 쓴다. 그래서 두 가지 문제가 생긴다.

- 과다 조회(over-fetching): 이 화면에 필요 없는 필드까지 받는다.
- 부족 조회(under-fetching): 한 번으로는 모자라 여러 번 요청한다. 앞 응답을 봐야 다음 주소를 알면, 요청이 차례로 이어진다.

요청이 차례로 이어지면 네트워크 왕복 시간이 요청 수만큼 쌓인다. 내 컴퓨터 안에서는 잘 보이지 않다가, 모바일 네트워크처럼 왕복이 긴 곳에서 커진다. 그래서 실험 1은 왕복 지연을 일부러 넣어서 잰다.

해결은 세 갈래다.

1. 화면 전용 묶음 주소(BFF, Backend For Frontend): 서버가 그 화면에 맞춘 주소를 하나 더 만든다. REST를 그대로 쓴다. 대신 화면이 바뀌면 서버도 바꿔야 한다.
2. GraphQL: 클라이언트가 필요한 필드를 쿼리에 적는다. 서버는 화면을 몰라도 된다. 대신 서버가 "어떤 쿼리든" 감당해야 한다.
3. gRPC: 서버 사이 통신에서 쓰는 방식이다. 화면 묶음은 결국 메서드 하나(`GetHomeScreen`)로 만든다. 줄어드는 것은 요청 수가 아니라 본문 크기와 직렬화 비용이다.

### GraphQL에서 새로 생기는 일

- N+1: 필드마다 리졸버(그 필드 값을 구하는 함수)가 따로 돈다. 책 50권의 저자를 물으면, 리졸버가 저자를 하나씩 읽어 조회가 50번 더 나간다(5단계의 N+1과 같은 모양). 해결은 DataLoader다. 한 요청 안에서 같은 차례에 나온 번호를 모아 한 번에 읽는다. DataLoader는 요청마다 새로 만들어, 다른 사용자의 결과와 섞이지 않게 한다(strawberry 문서).
- 비싼 쿼리: 클라이언트가 쿼리를 정하므로, 깊게 겹치거나(책 → 저자 → 책 → …) 목록 안에 목록을 겹친 쿼리 하나가 서버를 오래 붙잡을 수 있다. graphql.org의 보안 안내는 깊이 제한, 별칭 수 제한, 비용(복잡도) 제한, 그리고 저장해 둔 쿼리만 받는 방법(trusted documents)을 든다.
- 스키마 조회(인트로스펙션): 기본으로 열려 있어 누구나 전체 스키마를 받는다. 같은 안내는 끄는 것을 "숨겨서 지키기"(security through obscurity)라 부르고, 그것만으로는 충분하지 않다고 적는다. 권한 확인과 저장해 둔 쿼리가 본 방어다.
- 필드마다 권한: 주소가 하나라서, 공개 조회(책, 저자)와 회원 조회를 한 주소에 섞으면 "이 주소는 로그인 필요" 식으로 막을 수 없다(서비스 전체가 로그인을 요구한다면 주소 단위로 막을 수 있다. 이 예제는 둘을 섞었다). 남의 대여 기록이 붙은 필드에 다른 경로(별칭, 조각, 다른 타입에서 들어오는 길)로 닿지 못하게, 권한은 리졸버마다(이 예제는 응용 계층의 조회마다) 확인한다.

### gRPC에서 새로 생기는 일

- 본문이 protobuf 바이너리다. 필드 이름 대신 필드 번호를 보낸다. 그래서 작고, 대신 사람이 바로 읽을 수 없다.
- 마감 시각(deadline): grpc.io 안내는 "기본으로 마감이 없어서 클라이언트가 사실상 영원히 기다릴 수 있다"고 적고, 호출마다 마감을 정하라고 권한다(10단계의 시간 제한과 같은 이야기다). 클라이언트가 정한 마감은 서버에도 전달되고, 서버는 마감이 지나면 호출을 취소한다. 다만 서버가 시작한 일을 멈추는 것은 서버 코드의 몫이다.
- 스트리밍: 요청 하나에 응답 여러 개(서버 스트리밍), 그 반대(클라이언트 스트리밍), 양쪽 모두(양방향)를 한 연결에서 보낼 수 있다.
- 브라우저: grpc.io 블로그는 브라우저에서 HTTP/2 gRPC를 그대로 구현하는 것은 지금 불가능하다고 적는다. 브라우저 API로는 HTTP/2 프레임을 직접 다룰 수 없기 때문이다. 그래서 gRPC-Web이라는 별도 형식과, 그것을 gRPC로 바꿔 주는 중계 서버(예: Envoy)를 둔다. gRPC-Web은 단항 호출과 서버 스트리밍(`grpcwebtext` 형식일 때만)만 지원하고, 클라이언트 스트리밍과 양방향은 지원하지 않는다(gRPC-Web README).

### 오류 모양: 문제 상세, GraphQL errors, gRPC 상태 코드

세 방식은 오류를 다르게 알린다. 실험 5에서 같은 상황을 세 방식으로 보냈다.

- REST: 상태 코드가 결과를 말하고, 본문은 RFC 9457 문제 상세(`application/problem+json`)다(3단계).
- GraphQL: 실행 중 오류는 본문의 `errors` 배열에 담긴다. 일부 필드만 실패하면 `data`의 나머지는 채워지고 `errors`가 함께 온다(부분 성공). 오류 종류는 `extensions.code` 같은 곳에 서버가 정해 넣는다. 표준 코드 목록은 없다.
  - GraphQL over HTTP 명세는 아직 초안이다(저장소 README에 "Stage 2: Draft"). 초안은 `application/graphql-response+json` 미디어 타입을 정하고, 검증 실패에 422를 권한다. 실행 중 오류는 초안 안에서도 두 곳이 다르다. 5.4절 본문은 `data`와 `errors`가 함께 있으면 294를 권하고, 5.4.1절의 예시는 실행 중 필드 오류에 200을 권한다. `application/json`만 받는 옛 클라이언트에게도 상태 코드는 같게 두고, 2xx일 때만 `Content-Type`을 `application/json`으로 바꾸라고 적는다.
  - 이 예제가 쓰는 strawberry 0.343.1은 검증 실패와 부분 성공에 모두 200과 `application/json`으로 답했다(`Accept`에 새 미디어 타입을 넣어도 같았다. 실험 스크립트 밖에서 따로 요청해 직접 확인). 초안을 따르지 않는 셈이다. 이 예제는 strawberry 동작을 그대로 두었다.
- gRPC: `grpc-status` 코드와 메시지로 알린다. `google/rpc/code.proto`는 코드마다 대응하는 HTTP 상태를 주석으로 적는다(`NOT_FOUND` → 404, `INVALID_ARGUMENT` → 400, `UNAUTHENTICATED` → 401, `DEADLINE_EXCEEDED` → 504, `INTERNAL` → 500 등). 반대 방향(HTTP 상태 → gRPC 코드) 표는 gRPC 저장소의 문서에 따로 있는데, 이 표는 "grpc-status가 없는 응답을 받은 클라이언트만" 쓰고 서버는 쓰지 말라고 적는다. 두 방향은 대칭도 아니고 1대1도 아니다.

이 예제의 대응은 아래와 같다. 세 방식이 같은 응용 계층 오류(도메인의 `NotFound`, `Unauthenticated`, `InvalidInput`)를 각자의 모양으로 바꾼다.

| 응용 계층 오류 | REST | GraphQL(`extensions.code`) | gRPC |
|---|---|---|---|
| 로그인 필요 | 401 + `WWW-Authenticate: Bearer` | `UNAUTHENTICATED` | `UNAUTHENTICATED` |
| 없음, 또는 남의 것 | 404 | `NOT_FOUND` | `NOT_FOUND` |
| 입력이 규칙 밖 | 422 | `BAD_USER_INPUT` | `INVALID_ARGUMENT` |
| 예상하지 못한 오류 | 500, 내용 감춤 | "내부 오류가 났습니다", 내용 감춤 | `INTERNAL`, 내용 감춤 |

### 스키마를 바꾸는 규칙

- REST: 8단계에서 본 대로 주소(`/v1`, `/v2`)나 헤더로 버전을 나누고, `Deprecation`, `Sunset` 헤더로 알린다.
- GraphQL: graphql.org(Schema Design)는 버전을 두지 않고 스키마를 계속 고쳐 나가는 방식을 권한다. 다만 늘 그렇지는 않다. Shopify GraphQL Admin API는 주소에 버전을 넣는다(예: `/admin/api/2026-10/graphql.json`, Shopify 문서). 버전을 두지 않는 경우에는 필드를 더하고, 옛 필드에 `@deprecated(reason: …)`를 붙여 옮기게 한 뒤, 쓰는 곳이 없어지면 지운다. 지우는 순간 그 필드를 쓰는 옛 쿼리는 검증 오류가 된다(실험 8).
- protobuf: 필드 번호가 곧 회선 위의 이름이다. 번호를 바꾸거나 지운 번호를 다시 쓰면 옛 데이터를 엉뚱하게 읽는다. protobuf 문서는 지운 필드의 번호와 이름을 `reserved`로 막으라고 적는다. 새 필드를 더하는 것은 바이너리 형식에서는 안전하다. 옛 코드는 모르는 필드를 보관했다가 다시 보낼 때 함께 보낸다(proto3 문서 "Unknown Fields", 실험 8). 다만 JSON으로 바꾸면 모르는 필드는 사라진다.

## 비교한 방식

### 예제 코드의 구성

- 폴더: `lab/s11_api_styles/`
- 10단계 코드를 복사하지 않았다(시험 DB 보호 장치, 곧 `pg_support.py`의 주소 비교와 접속 확인 부분과 그 시험 `test_guard.py`만 10단계에서 가져와 고쳐 썼다). 10단계 서비스(결제, 멱등 키, 마이그레이션 9개)를 세 방식으로 모두 옮기면 비교할 부분보다 옮기는 코드가 훨씬 커진다. 그래서 홈 화면에 필요한 것(회원, 책, 저자, 대여, 대여 이벤트)만 가진 작은 도메인과 응용 계층을 새로 만들고, 그 위에 표현 계층 세 개를 올렸다. "본인 또는 관리자만" 규칙은 앞 단계와 같은 뜻으로 다시 썼다. 연체료 합계(연체 하루 100원)는 이 단계에서 정한 규칙이다. 10단계는 결제할 금액이 범위 안인지만 검사했다.
- 날짜는 예제 시계로 2026-12-01에 고정했다. 그래서 연체일과 연체료는 실행 날짜와 관계없이 같다(1번 회원: 연체 11일 + 3일 = 14일, 1,400원).

| 파일 | 계층 | 하는 일 |
|---|---|---|
| `library/domain.py` | 도메인 | 값(회원, 책, 저자, 대여, 홈 화면)과 규칙(연체일, 연체료, 추천, 본인 또는 관리자, 입력 범위). 다른 계층과 프레임워크를 불러오지 않는다 |
| `library/ports.py` | 도메인 | 저장소, 시계, 토큰 확인의 약속 |
| `library/services.py` | 응용 | 세 표현 계층이 함께 부르는 조회. 회원 조회는 매번 권한을 확인한다. 홈 화면 묶음(`home_screen`)은 저장소를 많아야 5번 부른다(1번 회원, 추천 5권일 때 5번. 대여 기록이 없는 회원은 2번, 추천 상한 0이면 4번) |
| `library/rest_api.py` | 표현 | REST 주소: 자원 주소 6개와 홈 화면 묶음 주소 1개 |
| `library/graphql_api.py` | 표현 | GraphQL 스키마와 리졸버, DataLoader, 깊이·별칭·비용 제한, 저장해 둔 쿼리 글 |
| `library/grpc_api.py`, `library/library.proto` | 표현 | gRPC 서비스 구현(단항 `GetHomeScreen`, 서버 스트리밍 `WatchRentalEvents`)과 계약 |
| `library/auth_header.py` | 표현 | `Bearer` 토큰 꺼내기(HTTP 헤더와 gRPC 메타데이터가 함께 씀) |
| `library/pg_repo.py`, `schema.sql`, `library/memory_repo.py` | 인프라 | 저장소 두 개. 메서드 하나가 SQL 문 하나다(조회 수를 세어 N+1을 본다) |
| `library/tokens.py`, `library/clock.py` | 인프라 | JWT 확인, 고정 시계 |
| `library/config.py`, `library/composition.py`, `library/main.py`, `library/grpc_main.py` | 조립 지점 | 환경 변수 검사(틀리면 서버를 켤 때 멈춤), 저장소 고르기, HTTP 서버, gRPC 서버 |
| `clients.py` | 클라이언트(앱 쪽) | 방식마다 홈 화면을 가져와 같은 모양으로 바꾼다. 실험과 시험이 함께 쓴다 |

- 의존 방향: 표현 → 응용 → 도메인. 세 표현 계층 파일(`rest_api.py`, `graphql_api.py`, `grpc_api.py`)은 서로를 불러오지 않고, 인프라도 불러오지 않는다. `test_layers.py`가 정해 둔 파일들의 직접 import를 읽어 확인한다. 간접 의존까지 보지는 않는다. HTTP 조립 지점(`main.py`)은 GraphQL 요청의 로그인 확인에 `rest_api.py`의 함수를 함께 쓴다.
- 시험 107개(`python -W ignore -m unittest -v`). 세 방식이 같은 화면을 내는지(`test_parity.py`), GraphQL 권한과 제한(`test_graphql.py`), gRPC 마감과 상태 코드(`test_grpc.py`), PostgreSQL에서 SQL 문 수(`test_pg.py`), 설정 검사(`test_config.py`)를 본다.

### 방식 A: REST 자원 주소 여러 번

- 파일: `library/rest_api.py`(서버), `clients.py`의 `rest_multi_sequential`, `rest_multi_waves`(앱 쪽)
- 앱은 `/members/1` → `/members/1/rentals` → 대여한 책마다 `/books/{id}` → 저자마다 `/authors/{id}` → `/members/1/fee` → `/members/1/recommendations`를 부른다. 이 데이터에서 10번이다.
- 두 가지로 보냈다. ① 차례로 하나씩 ② 서로 기다릴 필요 없는 것끼리 동시에. ②는 세 차례(회원·대여·연체료·추천 → 책 → 저자)로 끝난다. 책 번호는 대여 목록을, 저자 번호는 책 응답을 봐야 알기 때문이다. 세 차례는 이 클라이언트가 묶은 방식이다. 추천 응답에 이미 있는 저자 번호는 책 응답을 기다리지 않고 물을 수도 있다.
- 요청 수는 데이터에 따라 다르다. ①은 대여 건마다 책을 부르고, ②는 같은 책 번호를 한 번만 부른다. 같은 책을 여러 건 빌린 회원이면 두 수가 달라진다. 이 데이터에서는 둘 다 10번이다.

### 방식 B: REST 화면 전용 묶음 주소(BFF)

- 파일: `library/rest_api.py`의 `GET /screens/home/{member_id}`
- 응용 계층의 `home_screen` 하나를 부른다. 응답에는 화면에 쓰는 필드만 넣는다.

```json
{"member": {"id": 1, "name": "김민준"},
 "rentals": [{"id": 2, "due_on": "2026-11-20", "overdue_days": 11,
              "book": {"id": 1, "title": "김하늘의 책 1", "author": {"id": 1, "name": "김하늘"}}}],
 "fee": {"total": 1400, "currency": "KRW"},
 "recommendations": [{"id": 3, "title": "김하늘의 책 3", "author": {"id": 1, "name": "김하늘"}}]}
```

(대여와 추천은 줄여 적었다.)

### 방식 C: GraphQL (strawberry-graphql 0.343.1)

- 파일: `library/graphql_api.py`, 주소 `POST /graphql`, `GET /graphql`, `GET /graphql/persisted/{name}`
- 라이브러리는 strawberry를 골랐다. 파이썬 타입 표기로 스키마를 쓰고, FastAPI에 붙이는 라우터와 DataLoader, 제한 확장을 함께 준다. 버전은 `lab/requirements.txt`에 고정했다.
- 홈 화면 쿼리(저장해 둔 쿼리 `home`과 같은 글):

```graphql
query Home($id: Int!, $limit: Int!) {
  member(id: $id) {
    id name
    rentals { id dueOn overdueDays book { id title author { id name } } }
    fee { total }
    recommendations(limit: $limit) { id title author { id name } }
  }
}
```

- 지키는 것
  - 권한: `member`와 그 아래 필드(`rentals`, `fee`, `recommendations`)는 리졸버마다 응용 계층의 권한 확인을 거친다. 남의 회원 번호를 물으면 `data.member`는 `null`, `errors`에 `NOT_FOUND`가 온다(없는 회원과 같은 답). 책 → 저자 → 책 경로에는 회원과 대여 필드가 없어, 지금 스키마에는 공개 필드로 돌아 들어갈 길이 없다. 스키마에 필드를 더할 때마다 이 점을 다시 봐야 한다. 권한 판단은 서명된 토큰의 역할을 믿는다(`make_token.py`는 실습용 발급기다).
  - N+1: 설정 `BOOKS_GRAPHQL_LOADER`로 DataLoader(기본)와 하나씩 읽기(`naive`, 비교용)를 바꾼다.
  - 비싼 쿼리: 실행 전에 문서만 보고 거절한다. 깊이 8, 별칭 30개, 비용 2,000, 토큰 2,000개가 기본값이다. 비용은 필드 하나를 1로 치고, 목록 아래 필드는 목록에서 나올 수 있는 개수만큼 곱한다(`first`나 `limit` 인자, 인자가 변수면 그 인자의 상한, 인자를 생략한 추천은 기본값 5, 인자가 없는 목록은 10으로 친다). 인자가 없는 목록(`Author.books`, `Member.rentals`)은 저장소가 10개로 자르지 않으므로 10은 상한이 아니라 추정이다. 실제 데이터가 10건을 넘으면 비용을 적게 센다(예제 데이터는 저자마다 책 5권, 회원마다 반납하지 않은 대여 3건 이하). 이름 있는 조각, 인라인 조각(`... on Book`), 스키마 조회 필드(`__schema` 아래)도 비용에 넣는다(시험으로 확인).
  - 깊이·별칭·비용은 strawberry의 확장(`QueryDepthLimiter`, `MaxAliasesLimiter`) 대신 직접 만든 검증 규칙(`limit_rule`)으로 잰다. 두 확장은 조각(fragment)을 만날 때마다 다시 펼쳐서, 조각 폭탄에서 검사 시간이 크게 늘었다(실험 4). 직접 만든 규칙은 조각을 이름별로 한 번만 계산해 기억한다.
  - 스키마 조회는 기본으로 껐다(`BOOKS_GRAPHQL_INTROSPECTION=on`으로 연다). `__typename`은 쓸 수 있다.
  - 예상하지 못한 오류의 메시지는 감춘다(strawberry 기본은 예외 메시지를 그대로 보낸다. 직접 확인). 검증 오류와 응용 계층 오류는 그대로 보낸다.
  - 요청 본문은 64KB까지 받는다. 아주 긴 쿼리 글은 파싱 전에 413으로 거절한다. `GET /graphql?query=…`처럼 주소의 `?` 뒤에 쿼리를 넣으면 본문 한도가 닿지 않으므로, `?` 뒤는 8KB까지로 따로 막았다(넘으면 414).
  - strawberry 0.343.1에서 직접 확인하고 막은 것 세 가지. ① 본문이 `null`, 숫자, 문자열 같은 JSON이면 500이 났다. 객체가 아니면 400으로 거절하게 했다. ② `[[[[…]]]]`처럼 아주 깊게 겹친 JSON 본문도 500이 났다(파이썬 `json`의 `RecursionError`). 400으로 바꿨다. ③ `PUT /graphql`의 405 응답에 `Allow: GET`만 붙었다. `GET, POST`로 고쳤다.
- 저장해 둔 쿼리(`GET /graphql/persisted/home?variables=…`): 앱은 쿼리 글 대신 이름만 보낸다. 서버는 아는 쿼리만 실행하고, 응답에 `ETag`와 `Cache-Control`을 붙인다. 로그인한 요청은 `private, no-cache`, 로그인하지 않은 요청은 `public, max-age=60`, 오류가 섞인 응답은 `no-store`다. 오류가 섞인 응답에는 `If-None-Match`가 맞아도 304를 보내지 않는다. 9단계와는 규칙이 다르다. 9단계는 인증한 요청의 응답에 `no-store`를 줬다(쿠키 인증이 있어서). 여기는 `Bearer` 토큰만 쓰므로, 로그인한 정상 응답을 브라우저에만 두고 `ETag`로 다시 물을 수 있게 `private, no-cache`로 정했다(이 예제가 정한 값).
- 저장해 둔 쿼리 주소를 더해도 `/graphql`은 아무 쿼리나 계속 받는다. 그쪽의 비싼 쿼리는 위의 제한이 막는다. 저장해 둔 쿼리만 받게 하려면 `/graphql`을 닫아야 한다. 등록한 `home`도 대여 수와 추천 후보 수에 따라 일이 늘어난다.

### 방식 D: gRPC (grpcio 1.86.0, protobuf 7.36.2)

- 파일: `library/library.proto`, `library/grpc_api.py`, `library/grpc_main.py`
- 계약(줄여 적음):

```protobuf
syntax = "proto3";
package library.v1;

message GetHomeScreenRequest {
  int32 member_id = 1;
  optional int32 recommendation_limit = 2;  // 안 보내면 5. optional 이라 "안 보냄"과 0을 구분한다
}
message HomeScreen {
  Member member = 1;
  repeated RentalItem rentals = 2;
  Fee fee = 3;
  repeated Book recommendations = 4;
}
service LibraryService {
  rpc GetHomeScreen(GetHomeScreenRequest) returns (HomeScreen);
  rpc WatchRentalEvents(WatchRentalEventsRequest) returns (stream RentalEvent);
}
```

- 인증은 메타데이터 `authorization: Bearer <토큰>`이다(HTTP 헤더와 같은 형식).
- 만든 코드(`library_pb2_grpc.py`)의 등록 함수 대신 처리기를 직접 등록했다. 이유는 둘이다(둘 다 직접 확인).
  1. 요청 바이트를 읽지 못하면 grpcio는 `INTERNAL`로 답한다. `INTERNAL`은 HTTP 500에 해당하므로, 요청 잘못인 `INVALID_ARGUMENT`로 바꿨다.
  2. 처리기에서 예상하지 못한 예외가 나면 grpcio는 `UNKNOWN`과 함께 예외 메시지를 보낸다. 내부 사정이 새지 않게 `INTERNAL`과 짧은 메시지로 바꿨다.
- 서버 스트리밍은 이벤트를 보내기 전에 `context.is_active()`를 보고, 클라이언트가 떠났거나 마감이 지났으면 멈춘다.
- 연체료 합계의 값 범위는 방식마다 다르다. GraphQL `Int`는 32비트(약 21억까지, GraphQL 명세), gRPC는 `int64`, REST는 파이썬 정수다. 21억을 넘는 합계면 세 방식이 같은 답을 내지 못한다. 예제 데이터에는 그런 값이 없어 확인하지 않았다.

## 실험 전 내 예상 (직접 쓰기)

아래 실험 결과를 보기 전에, 각 방식에서 어떤 결과가 나올지 예상해 적는다. 틀려도 된다. 틀린 곳이 이 단계에서 배울 곳이다.

| 실험 | 내 예상 | 맞았나 |
|---|---|---|
| 1. 왕복 50ms를 넣으면 REST 10번(차례로)과 묶음 주소 한 번의 시간 차이는 얼마쯤일까. 같은 10번을 동시에 보내면 얼마나 줄까 | | |
| 1. 묶음 주소, GraphQL, gRPC는 모두 요청 한 번이다. 시간 차이가 날까. 난다면 무엇 때문일까 | | |
| 2. `POST /graphql` 응답을 HTTP 캐시가 저장할 수 있을까 | | |
| 3. 책 50권과 저자를 GraphQL로 물으면 SQL 문이 몇 개 나갈까. DataLoader를 쓰면 | | |
| 4. 깊이 제한만 있으면 비싼 쿼리를 모두 막을 수 있을까 | | |
| 6. 같은 화면을 protobuf로 보내면 JSON의 몇 분의 일이 될까. 한글 문자열이 많을 때도 그럴까 | | |
| 7. 마감 0.25초로 0.1초마다 하나씩 오는 스트림을 받으면 몇 개를 받을까. 서버는 언제 멈출까 | | |
| 8. protobuf 필드의 타입만 바꾸면(같은 번호) 옛 데이터를 읽을 때 오류가 날까 | | |

## 실험

- 환경: 한 대의 개발용 PC(Windows 11), Python 3.14.6, FastAPI 0.162.2, uvicorn 0.54.0, httpx 0.28.1, strawberry-graphql 0.343.1, graphql-core 3.3.2, grpcio 1.86.0, protobuf 7.36.2(구현: upb), PostgreSQL 17.12(Docker, api-lab, 5470번 포트, 시험 전용 DB `library_s11_test`)
- 데이터: 저자 10명, 책 50권, 회원 5명(1–4번 일반, 5번 관리자), 대여 6건. 1번 회원은 반납하지 않은 대여 3건(연체 11일, 0일, 3일), 추천 5권
- 실행한 명령 (`api/lab/s11_api_styles` 폴더에서)

```
docker compose -p api-lab -f ../docker-compose.yml up -d --wait
python experiment.py --out results.txt
python external_check.py --out external_results.txt
```

- `--wait`는 DB가 접속을 받을 때까지 기다린다. `experiment.py`는 시험 전용 DB(`library_s11_test`)를 스스로 만들고 비운 뒤, 빈 포트에 HTTP 서버와 gRPC 서버를 직접 띄운다. 서버를 손으로 띄워 `curl.exe`로 불러 보는 방법(서버용 DB 준비 `setup_db.py`, 모든 터미널에 같은 서명 키, `--no-proxy-headers`)은 `api/README.md`의 11단계 실행 표에 있다.
- 범위와 한계
  - 클라이언트(실험 스크립트), HTTP 서버(uvicorn, REST와 GraphQL), gRPC 서버를 같은 PC에서 각각 다른 프로세스로 띄우고 루프백(127.0.0.1)으로 통신한다. 실제 네트워크의 대역폭, 손실, 혼잡은 없다.
  - 왕복 지연은 클라이언트와 서버 사이에 둔 TCP 중계기로 흉내 냈다. 중계기는 받은 덩어리마다 "받은 시각 + 25ms"가 될 때까지 기다렸다가 넘긴다(한 방향 25ms, 요청 하나의 왕복에 50ms). 덩어리마다 시각을 따로 재므로, 한 연결에 여러 덩어리가 이어 와도 지연이 쌓이지 않는다. 대역폭 제한은 흉내 내지 않는다.
  - 중계기의 실제 지연은 50ms보다 조금 컸다. 가장 작은 요청(`GET /books/1`)의 중앙값이 7.04ms에서 61.94ms가 되어 54.89ms 늘었다(두 중앙값은 결과 파일에 소수 둘째 자리까지 반올림해 적혀, 빼기가 0.01ms 어긋난다. 아래에서는 약 55ms로 쓴다)(추측: 스레드 깨우기와 Windows 타이머 오차).
  - TCP 연결을 맺는 단계에는 지연을 넣지 않았다. 시간을 재기 전에 예열 요청으로 연결을 미리 열어 두므로, 잰 시간에는 연결 맺기가 들어가지 않는다. TLS는 쓰지 않았다. 실제 모바일 환경에서는 연결 맺기와 TLS 악수가 더해진다.
  - HTTP는 HTTP/1.1(uvicorn `--http h11`), gRPC는 HTTP/2다. 압축은 어느 쪽도 켜지 않았다.
  - 바이트는 중계기를 지난 TCP 데이터(HTTP 헤더와 본문, HTTP/2 프레임)다. TCP/IP 헤더는 세지 않았다.
  - 데이터가 작다(대여 3건, 추천 5권). 화면이 커지면 요청 수, 바이트, SQL 문 수가 달라진다. 실험 1의 표 아래에 요청 수 계산식을 적었다.
  - 시간을 재는 실험(1, 3, 4, 6, 7)은 3회차로 나눠 적었다. 회차마다 예열한 뒤 여러 번 재서 최소 / 중앙값 / 90% / 최대를 적었다. 실험 1은 회차마다 방식 순서를 돌렸다.
  - 시간을 재지 않는 결과(요청 수, 바이트, SQL 문 수, 상태 코드, 크기)는 스크립트 안에서 두 번 돌려 같은지 확인하고 한 번만 적었다.
  - 실험 스크립트는 결과 파일을 UTF-8로 직접 쓴다. `PYTHONIOENCODING` 없이 실행해도 끝까지 돈다. 걸린 시간은 214초(3분 34초)였다.
- 결과 원본: `lab/s11_api_styles/results.txt`, `lab/s11_api_styles/external_results.txt`

### 실험 1. 회원 홈 화면 하나 (uvicorn, gRPC 서버, PostgreSQL, 지연 중계기)

여섯 가지로 같은 화면을 가져왔다. 클라이언트가 응답을 같은 모양으로 바꾼 뒤 비교하면 여섯 가지 모두 같다(`test_parity.py`가 확인). 원본 응답의 필드는 서로 다르다. 예를 들어 GraphQL 쿼리는 통화(`currency`)를 묻지 않는다.

요청 수와 바이트(지연 없음, 예열 뒤 10번 재서 가장 자주 나온 값):

| 방식 | 요청 수 | 보낸 바이트 | 받은 바이트 | 합계 | 서버가 보낸 SQL 문 수 |
|---|---|---|---|---|---|
| REST 여러 번(차례로) | 10 | 3,521 | 2,424 | 5,945 | 15 |
| REST 여러 번(동시에, 3차례) | 10 | 3,521 | 2,424 | 5,945 | 15 |
| REST 묶음 주소(BFF) | 1 | 362 | 1,028 | 1,390 | 5 |
| GraphQL POST | 1 | 685 | 1,216 | 1,901 | 11 |
| GraphQL 저장해 둔 쿼리(GET) | 1 | 409 | 1,086 | 1,495 | 11 |
| gRPC 단항 호출 | 1 | 249 | 453 | 702 | 5 |

- REST 여러 번의 요청 수 = 회원 1 + 대여 목록 1 + 책(대여 건수) + 저자(서로 다른 저자 수) + 연체료 1 + 추천 1. 이 데이터에서는 1 + 1 + 3 + 3 + 1 + 1 = 10이다. 대여가 늘면 책과 저자 요청이 그만큼 는다.
- SQL 문 수는 시간과 바이트를 잰 서버가 아니라, 같은 프로세스에 띄운 앱과 gRPC 서버에서 따로 셌다. 저장소가 SQL을 보내기 직전에 센 값이다.
- gRPC 바이트는 같은 연결의 세 번째 호출부터 잰 값이다. HTTP/2 헤더 압축(HPACK) 덕분에 두 번째 호출부터 헤더가 작아진다. 가끔 호출과 상관없는 HTTP/2 제어 프레임이 끼어 17–30바이트가 더 세어져서, 가장 자주 나온 값을 적었다.

걸린 시간(ms, 중앙값. 회차마다 예열 5번 뒤 20번):

| 왕복 지연 | 회차 | REST 여러 번(차례로) | REST 여러 번(동시에) | REST 묶음 주소 | GraphQL POST | GraphQL 저장해 둔 쿼리 | gRPC |
|---|---|---|---|---|---|---|---|
| 0ms | 1 | 64.6 | 48.4 | 10.5 | 23.6 | 26.0 | 5.7 |
| 0ms | 2 | 70.1 | 43.1 | 10.4 | 23.4 | 22.1 | 5.5 |
| 0ms | 3 | 74.7 | 45.2 | 11.4 | 23.2 | 23.4 | 6.4 |
| 50ms | 1 | 627.6 | 220.1 | 67.2 | 79.7 | 80.3 | 65.7 |
| 50ms | 2 | 623.9 | 218.3 | 67.6 | 80.6 | 79.1 | 62.4 |
| 50ms | 3 | 623.6 | 216.6 | 68.0 | 81.2 | 81.1 | 64.6 |

(최소, 90%, 최대는 결과 원본에 있다.)

- 결과 해석
  - 왕복 지연이 생기면 요청 수가 시간을 정했다. REST 10번을 차례로 보내면 중앙값 623.6–627.6ms였다. 왕복 하나에 약 55ms(중계기 확인 값)이므로 10번이면 약 549ms다. 나머지에는 서버 처리, 클라이언트 처리, 중계기의 대기가 섞여 있다(추측: 나눠 재지 않았다). 같은 10번을 동시에 보내도 216.6–220.1ms였다. 앞 응답을 봐야 다음 번호를 알기 때문에 세 차례가 남는다. 세 차례 × 약 55ms = 약 165ms에 나머지 시간이 더해진 값이다.
  - 요청 한 번인 방식(묶음 주소, GraphQL, gRPC)은 지연이 있어도 62.4–81.2ms였다. 차례로 보낸 REST의 약 8분의 1에서 10분의 1이다.
  - 요청 수가 같아도 차이가 났다. 지연이 없을 때 묶음 주소 10.4–11.4ms, GraphQL POST 23.2–23.6ms, gRPC 5.5–6.4ms였다. 이 차이에는 세 가지가 섞여 있어, 방식 하나의 효과로 나눠 말할 수 없다.
    1. 서버 안의 SQL 문 수: 묶음 주소와 gRPC는 `home_screen` 하나(SQL 5개)를 부른다. GraphQL은 필드마다 리졸버가 따로 응용 계층을 부르고, 회원 필드(`rentals`, `fee`, `recommendations`)마다 권한을 다시 확인하느라 회원과 대여를 다시 읽어 SQL이 11개였다(회원 조회 4, 대여 조회 3, 책 조회 2, 추천 후보 조회 1, 저자 조회 1. 메모리 저장소로 메서드마다 세어 직접 확인).
    2. 프레임워크 처리: strawberry가 쿼리를 파싱하고 검증하고 실행하는 시간. FastAPI의 JSON 응답과 grpcio의 protobuf 응답 처리의 차이.
    3. 전송: HTTP/1.1 + JSON과 HTTP/2 + protobuf의 차이.
  - 바이트는 REST 여러 번이 5,945바이트로 가장 컸다. 보낸 바이트(요청 헤더만, 10번에 3,521바이트, 한 번에 약 352바이트)가 받은 바이트(2,424)보다 컸다. 요청마다 같은 헤더(토큰 포함)를 다시 보내기 때문이다. 화면에 안 쓰는 필드(대여일, 재고 수, 저자 번호)도 받았다. gRPC는 송수신 합계 702바이트로 묶음 주소(1,390)의 약 절반이었다. 이 값에는 헤더와 HTTP/2 프레임이 들어 있다. 본문만 비교한 값은 실험 6에 있다(protobuf 389, JSON 877바이트).
  - GraphQL POST는 쿼리 글 전체를 보내서 보낸 바이트(685)가 묶음 주소(362)의 약 2배였다. 저장해 둔 쿼리는 이름만 보내 409바이트였다.
  - 근거: 직접 확인(실행, 측정)

### 실험 2. HTTP 캐시와 GraphQL (uvicorn, PostgreSQL)

공개 데이터(책 3권과 저자)를 같은 쿼리로, 로그인하지 않고 가져왔다.

| 요청 | 상태 코드 | 요청 대상 길이(경로와 `?` 뒤, 바이트) | Cache-Control | ETag | 받은 바이트 | 조건부 다시 요청 | 그때 받은 바이트 |
|---|---|---|---|---|---|---|---|
| `POST /graphql` | 200 | 8 | 없음 | 없음 | 443 | - | - |
| `GET /graphql?query=…` | 200 | 229 | 없음 | 없음 | 443 | - | - |
| `GET /graphql/persisted/books` | 200 | 77 | `public, max-age=60` | 있음 | 469 | 304 | 181 |

- 결과 해석
  - `POST` 응답에는 strawberry가 캐시 헤더를 붙이지 않았다. RFC 9110 9.3.3절은 `POST` 응답도 신선도 정보와 같은 주소의 `Content-Location`이 있으면 저장할 수 있다고 적지만, 공유 캐시와 CDN은 대개 `GET`만 저장한다(추측: 이 예제에서 CDN으로 확인하지 않았다).
  - `GET /graphql` 응답에도 캐시 헤더가 없었다. strawberry가 붙이지 않았기 때문이고, 서버가 붙이려면 붙일 수 있다.
  - `GET /graphql`은 주소로 캐시 열쇠를 만들 수 있지만, 쿼리 글 전체가 주소에 들어가 229바이트가 됐다. 쿼리가 길면 주소 길이 제한에 걸릴 수 있다.
  - 저장해 둔 쿼리는 주소가 77바이트였고, `ETag`로 다시 물으면 304와 181바이트가 왔다(본문 없음). 9단계의 HTTP 캐시를 그대로 쓸 수 있다. 다만 서버는 쿼리를 실행하고 직렬화한 뒤에 `ETag`를 비교하므로, 304는 보내는 바이트를 줄일 뿐 서버 일은 줄이지 않는다(9단계의 본문 해시 ETag와 같다). 이 주소는 서버가 아는 쿼리만 실행한다. 대신 쿼리를 바꿀 때마다 서버에 등록해야 한다.
  - 근거: 직접 확인(실행). 문서(graphql.org의 trusted documents)

### 실험 3. GraphQL N+1과 DataLoader (같은 프로세스의 앱, PostgreSQL)

| 쿼리 | 읽는 방식 | SQL 문 수 | 1회차 중앙값(ms) | 2회차 | 3회차 |
|---|---|---|---|---|---|
| 책 50권과 저자 | 하나씩(naive) | 51 | 61.1 | 54.4 | 43.5 |
| 책 50권과 저자 | DataLoader | 2 | 22.1 | 22.5 | 22.5 |
| 책 50권과 저자, 저자의 책 | 하나씩 | 101 | 76.0 | 78.4 | 79.5 |
| 책 50권과 저자, 저자의 책 | DataLoader | 3 | 34.2 | 32.8 | 38.4 |
| 회원 홈 화면 | 하나씩 | 20 | 27.7 | 28.2 | 25.3 |
| 회원 홈 화면 | DataLoader | 11 | 25.2 | 27.8 | 20.7 |

- 결과 해석
  - 하나씩 읽으면 SQL 문 수가 책 수만큼 늘었다(50권이면 1 + 50 = 51). 한 단계 더 겹치면 101이 됐다. DataLoader는 겹친 단계마다 한 번으로 모았다(2개, 3개).
  - 시간은 DataLoader 쪽이 약 2–3배 빨랐다(중앙값 기준 1.9–2.8배). PostgreSQL이 같은 PC의 Docker라 SQL 문 하나의 왕복이 짧다. DB가 다른 서버에 있으면 차이가 커질 것이다(추측: 측정하지 않았다. GraphQL은 조회를 스레드로 넘기므로 일부 왕복은 겹칠 수 있어, SQL 문 수에 그대로 비례하지는 않을 수 있다).
  - 홈 화면은 DataLoader로도 11개였다. 묶음 주소(5개)보다 많다. 회원 필드마다 권한을 다시 확인하며 회원과 대여를 다시 읽기 때문이다(회원 조회 4, 대여 조회 3). DataLoader가 줄인 것은 책과 저자 조회이고, 권한 확인 때문에 반복되는 조회는 그대로다. 요청 하나 안에서 권한 확인 결과를 기억하면 줄일 수 있지만, 이 예제는 "필드마다 권한 확인"을 단순하게 보이려고 그대로 두었다.
  - SQL 문 수는 저장소가 보낸 문장 수를 센 값이다. 메모리 저장소의 조회 수와 같다는 것을 시험으로 확인했다(`test_pg.py`).
  - 근거: 직접 확인(실행). 문서(strawberry DataLoader 안내)

### 실험 4. GraphQL 제한 (같은 프로세스의 앱, 메모리 저장소)

| 쿼리 | 상태 코드 | 결과 | 오류 코드 또는 메시지 |
|---|---|---|---|
| 깊이 10(책 → 저자 → 책 반복) | 200 | `data` 없음 | `QUERY_TOO_DEEP` |
| 깊이 10, 제한 끔 | 200 | `data` 있음 | |
| 별칭 31개 | 200 | `data` 없음 | `TOO_MANY_ALIASES` |
| 비용: 저자 100명 × 책 10 × 저자 × 책 10 (깊이 5, 비용 12,101) | 200 | `data` 없음 | `QUERY_TOO_COSTLY` |
| `id` 2,100번 반복(토큰은 그보다 많다) | 200 | `data` 없음 | 문서 토큰이 2,000개를 넘어 파싱 중단 |
| 조각 폭탄 20단계(조각 정의 21개, 깊이 상한을 50으로 올림) | 200 | `data` 없음 | `QUERY_TOO_COSTLY`(기본 상한 8이면 `QUERY_TOO_DEEP`가 먼저 난다) |
| 스키마 조회(`__schema`), 기본값 | 200 | `data` 없음 | 스키마 조회가 꺼져 있다는 메시지 |
| 스키마 조회, 켬 | 200 | `data` 있음 | |

조각 폭탄 검사 시간(ms, 중앙값, 검증 단계만): 조각 F(i)는 F(i-1)을 두 번 펼친다. 펼친 쿼리의 필드 수는 단계마다 두 배, 깊이는 단계마다 2씩 는다(16단계면 깊이 34).

| 규칙 | 회차 | 8단계 | 12단계 | 14단계 | 16단계 |
|---|---|---|---|---|---|
| 기본 검증 규칙만 | 1 | 10.9 | 18.0 | 24.7 | 27.3 |
| 기본 검증 규칙만 | 2 | 10.9 | 13.5 | 16.8 | 26.4 |
| 기본 검증 규칙만 | 3 | 12.7 | 18.9 | 23.9 | 23.3 |
| strawberry `QueryDepthLimiter`(깊이 8) | 1 | 16.8 | 7.0 | 9.3 | 10.2 |
| strawberry `QueryDepthLimiter`(깊이 8) | 2 | 18.8 | 7.2 | 7.8 | 9.5 |
| strawberry `QueryDepthLimiter`(깊이 8) | 3 | 18.2 | 8.1 | 8.8 | 9.4 |
| strawberry `QueryDepthLimiter`(깊이 50) | 1 | 15.0 | 92.7 | 327.2 | 1,226.2 |
| strawberry `QueryDepthLimiter`(깊이 50) | 2 | 12.5 | 94.3 | 302.0 | 1,184.4 |
| strawberry `QueryDepthLimiter`(깊이 50) | 3 | 17.5 | 91.4 | 299.0 | 1,187.2 |
| strawberry `MaxAliasesLimiter`(30개) | 1 | 12.7 | 43.6 | 120.4 | 466.8 |
| strawberry `MaxAliasesLimiter`(30개) | 2 | 16.1 | 43.0 | 124.8 | 446.4 |
| strawberry `MaxAliasesLimiter`(30개) | 3 | 12.5 | 42.8 | 126.5 | 475.1 |
| 이 예제 `limit_rule`(깊이 8, 별칭 30, 비용 2,000) | 1 | 12.6 | 19.5 | 22.0 | 23.8 |
| 이 예제 `limit_rule` | 2 | 12.3 | 16.1 | 20.4 | 25.8 |
| 이 예제 `limit_rule` | 3 | 10.8 | 17.7 | 24.4 | 22.9 |

- 결과 해석
  - 깊이 제한만으로는 비싼 쿼리를 다 막지 못했다. 깊이 5인 쿼리(상한 8 안쪽)도 목록을 겹치면 비용이 12,101(필드 약 1만 2천 개)이 됐다. 그래서 비용 제한(2,000)이 따로 필요했다.
  - 조각 폭탄은 문서는 작지만(조각 정의 21개) 펼치면 필드가 단계마다 두 배가 된다. 이 예제 규칙은 조각을 이름별로 한 번만 계산해서, 16단계에서도 기본 검증 규칙만 돌린 시간(23.3–27.3ms)과 비슷했다(22.9–25.8ms).
  - strawberry `QueryDepthLimiter`는 깊이 8이면 빨리 끝났다. 깊이를 넘는 길마다 오류를 하나씩 내다가 graphql-core가 오류 100개에서 검증을 멈추기 때문이다. 상한을 50으로 올리면, 상한에 걸리지 않는 조각 폭탄을 펼친 모양 전체로 돌아서 16단계에 1,184.4–1,226.2ms가 걸렸다. `MaxAliasesLimiter`도 조각을 펼쳐 별칭을 세서 16단계에 446.4–475.1ms가 걸렸다. 두 단계마다 약 3–4배씩 늘었다.
  - 제한에 걸린 쿼리도 상태 코드는 200이었다(strawberry 동작). 위 "오류 모양" 절대로 GraphQL over HTTP 초안은 검증 실패에 422를 권한다(초안 5.4.1절).
  - 근거: 직접 확인(실행, 측정). 문서(graphql.org 보안 안내)

### 실험 5. 오류 모양 (같은 프로세스의 앱과 gRPC 서버, 메모리 저장소)

| 상황 | REST(`GET /screens/home/{id}`) | GraphQL(`POST /graphql`) | gRPC(`GetHomeScreen`) |
|---|---|---|---|
| 로그인 안 함 | 401 `application/problem+json` | 200, `data.member`는 `null`, `UNAUTHENTICATED` | `UNAUTHENTICATED`(HTTP 대응 401) |
| 남의 홈 화면 | 404 `application/problem+json` | 200, `data.member`는 `null`, `NOT_FOUND` | `NOT_FOUND`(HTTP 대응 404) |
| 회원 번호 0 | 422 `application/problem+json` | 200, `data.member`는 `null`, `BAD_USER_INPUT` | `INVALID_ARGUMENT`(HTTP 대응 400) |
| 깨진 요청 본문 | 해당 없음(`GET`이라 본문이 없다) | 400 `text/plain` "Unable to parse request body as JSON" | `INVALID_ARGUMENT`(HTTP 대응 400) |

부분 성공: 한 쿼리에서 남의 회원(`a`)과 공개 책(`b`)을 함께 물으면, 200과 함께 `"data": {"a": null, "b": {"title": "김하늘의 책 1"}}`, `"errors": [{"path": ["a"], "extensions": {"code": "NOT_FOUND"}, …}]`가 왔다.

- 결과 해석
  - 같은 응용 계층 오류가 세 가지 모양이 됐다. REST는 상태 코드만 봐도 결과를 알지만, GraphQL은 본문을 열어 봐야 안다. HTTP 상태 코드로 오류율을 세는 장치(접속 기록 집계, 게이트웨이 지표)는 GraphQL 오류를 놓친다. 9단계의 요청 수 제한은 요청 자체를 세므로 GraphQL 요청도 똑같이 센다.
  - 깨진 JSON 본문에 strawberry는 `text/plain` 400으로 답했다. 이 예제의 다른 오류(문제 상세)와도, GraphQL `errors`와도 다른 네 번째 모양이다. 고치지 않고 그대로 적어 둔다.
  - "회원 번호 0"은 REST 422, gRPC `INVALID_ARGUMENT`(HTTP 대응 400)로, 같은 상황인데 HTTP로 옮기면 숫자가 다르다. REST는 3단계에서 "모양은 맞는데 값이 규칙 밖"을 422로 정했고, `google/rpc/code.proto`는 `INVALID_ARGUMENT`를 400에 대응시킨다.
  - 근거: 직접 확인(실행). 문서(`google/rpc/code.proto`, GraphQL over HTTP 초안)

### 실험 6. protobuf와 JSON (같은 프로세스, 네트워크 없음)

같은 홈 화면을 protobuf 메시지와 JSON(묶음 주소의 응답 모양, 공백 없음, UTF-8)으로 바꿨다.

| 추천 상한(실제 추천 수) | protobuf 바이트 | JSON 바이트 | protobuf gzip | JSON gzip |
|---|---|---|---|---|
| 5(5권) | 389 | 877 | 198 | 310 |
| 20(8권. 예제 데이터에서 추천할 수 있는 책이 8권뿐이다) | 506 | 1,105 | 214 | 328 |

한 번당 시간(μs, 중앙값. 1,000번 묶음을 20번 재서, 추천 상한 20(실제 8권) 화면):

| 작업 | 1회차 | 2회차 | 3회차 |
|---|---|---|---|
| protobuf 만들기 + 직렬화 | 103.82 | 102.12 | 104.64 |
| JSON 만들기 + 직렬화 | 58.17 | 60.28 | 60.26 |
| protobuf 역직렬화 | 4.67 | 4.68 | 4.45 |
| JSON 역직렬화 | 43.69 | 45.94 | 43.68 |

- 결과 해석
  - protobuf가 JSON의 약 절반(389 대 877, 506 대 1,105)이었다. 필드 이름 대신 번호를 보내기 때문이다. 이 화면은 한글 제목과 이름이 많아서, 문자열 자체는 두 형식이 같은 바이트다. 숫자와 필드 이름이 많은 데이터면 차이가 더 커질 것이다(추측).
  - gzip으로 압축하면 차이가 줄었다(198 대 310). JSON의 반복되는 필드 이름이 압축으로 많이 줄기 때문이다.
  - 시간은 한쪽이 늘 빠르지 않았다. 역직렬화는 protobuf가 약 10배 빨랐지만, "만들기 + 직렬화"는 JSON이 더 빨랐다. protobuf 쪽은 파이썬 객체에서 메시지 객체를 하나씩 만드는 시간이 들어 있다. 파이썬 protobuf(upb 구현)와 파이썬 `json`(C 확장)의 비교라, 다른 언어나 구현에서는 결과가 다를 수 있다.
  - 근거: 직접 확인(측정)

### 실험 7. gRPC 서버 스트리밍과 마감 시각 (같은 프로세스의 gRPC 서버, 메모리 저장소)

서버는 1번 회원의 대여 이벤트 5개를 하나씩 보내고, 이벤트 사이에 0.1초 기다린다(천천히 생기는 이벤트를 흉내 냄).

- 마감 5초: 이벤트가 106, 208, 309, 411, 513ms에 하나씩 도착했다. 끝 상태는 `OK`.
- 마감 0.25초:

| 회차 | 받은 이벤트 수 | 끝 상태 | 끝난 시각(ms) | 서버가 보낸 이벤트 수(전체 5개) |
|---|---|---|---|---|
| 1 | 2 | `DEADLINE_EXCEEDED` | 259 | 2 |
| 2 | 2 | `DEADLINE_EXCEEDED` | 257 | 2 |
| 3 | 2 | `DEADLINE_EXCEEDED` | 259 | 2 |

- 결과 해석
  - 스트리밍은 첫 이벤트가 전체가 끝나기 전(106ms)에 왔다. 응답 하나에 모두 담는 단항 호출이면 마지막 이벤트까지 기다려야 한다.
  - 마감이 지나자 클라이언트는 257–259ms에 `DEADLINE_EXCEEDED`를 받았고, 서버가 내보낸 이벤트도 2개였다(서버의 생성기가 내보낸 수). 서버가 이벤트를 보내기 전에 `context.is_active()`를 확인하기 때문이다. 이 실험이 보여 주는 것은 "마감 뒤에는 다음 이벤트를 보내지 않는다"까지다. 서버가 이미 하고 있던 조회나 대기를 그 자리에서 끊는지, 서버 쪽 일이 끝난 시각은 재지 않았다. 이 확인이 없으면, 기다리는 사람이 없는 일을 서버가 끝까지 할 수 있다(grpc.io 안내가 "서버가 시작한 일은 서버가 멈춰야 한다"고 적는 이유).
  - 마감을 주지 않으면 grpcio는 마감 없이 기다린다(grpc.io 안내). 이 예제의 클라이언트 코드(`clients.grpc_unary`)는 기본 5초를 준다.
  - 근거: 직접 확인(실행). 문서(grpc.io Deadlines)

### 실험 8. 스키마 바꾸기 (protoc를 실행 중에 돌림)

protobuf: v1은 `Member { int32 id = 1; string name = 2; }`

| 바꾼 내용 | 결과 |
|---|---|
| 필드 추가(v2: `string email = 3`), 옛 코드(v1)가 새 메시지를 읽음 | 성공. `email`은 모르는 필드로 보관 |
| 옛 코드가 읽은 것을 다시 직렬화해 새 코드가 읽음 | `email='a@example.com'`. 모르는 필드를 지우지 않고 다시 보냈다 |
| 새 코드(v2)가 옛 메시지를 읽음 | 성공. `email=''`(기본값. "없음"과 구분하려면 `optional`) |
| 같은 번호의 타입 바꿈(v3: `int64 name = 2`) | 오류 없이 읽혔다. `name=0`. 옛 값은 회선 형식이 달라 모르는 필드로 빠졌다 |
| 지운 번호를 다시 씀(v4: `string nickname = 2`) | 오류 없이 읽혔다. `nickname='김민준'`(옛 이름이 별명이 됨) |
| 지운 번호를 `reserved`로 막고 다시 쓰려 함(v5) | protoc가 거절: `Field "nickname" uses reserved number 2.` |

GraphQL: 옛 앱은 `{ book { id title } }`을 보낸다.

| 스키마 | 옛 쿼리 결과 | 스키마 조회에 보이는 필드 |
|---|---|---|
| v1: `title` | 성공 | `id`, `title` |
| v2: `title`에 `@deprecated`, `name` 추가 | 성공 | `id`, `title`(폐지 예고: "name 을 쓰세요. 2027-06-30 에 지웁니다"), `name` |
| v3: `title` 지움 | 검증 오류: `Cannot query field 'title'` | `id`, `name` |

- 결과 해석
  - protobuf에서 위험한 변경은 오류 없이 지나갔다. 타입을 바꾸면 값을 조용히 잃었고, 지운 번호를 다시 쓰면 다른 뜻으로 읽혔다. `reserved`는 이런 실수를 코드를 만드는 단계(protoc)에서 막는다.
  - GraphQL은 지우는 순간 옛 쿼리가 실패했다. 그래서 `@deprecated`로 알리고, 그 필드를 아직 누가 쓰는지 서버 기록으로 확인한 뒤 지운다(추측: 이 예제는 필드 사용 기록을 남기지 않는다).
  - 근거: 직접 확인(실행). 문서(protobuf proto3 안내)

## 얻는 것과 포기하는 것

| 선택 | 얻는 것 | 포기하는 것 | 맞는 상황 | 근거 종류 |
|---|---|---|---|---|
| REST 자원 주소 여러 번 | HTTP 캐시, 상태 코드, 도구를 그대로 쓴다. 주소 하나가 여러 화면에 쓰인다 | 화면 하나에 요청 여러 번. 왕복 50ms에서 10번 차례로 623.6–627.6ms. 화면에 안 쓰는 필드도 받는다 | 공개 API, 자원 하나씩 다루는 화면, 캐시가 중요한 조회 | 직접 확인(실험 1, 2) |
| REST 묶음 주소(BFF) | 요청 한 번(67.2–68.0ms), SQL 5개, 화면에 맞춘 응답. HTTP 캐시와 상태 코드를 그대로 쓴다 | 화면마다 주소가 는다. 화면이 바뀌면 서버도 바꿔야 한다. 앱 팀과 서버 팀이 다르면 일정이 얽힌다(추측) | 화면 수가 많지 않고, 같은 팀이 앱과 서버를 함께 만들 때 | 직접 확인(실험 1). 추측(팀 부분) |
| GraphQL | 클라이언트가 필드를 골라 요청 한 번에 받는다(79.7–81.2ms). 서버를 바꾸지 않고 화면을 바꿀 수 있다. 스키마가 계약이자 문서다 | 비싼 쿼리, N+1, 필드마다 권한을 직접 막아야 한다. `POST`라 HTTP 캐시가 어렵다. 오류가 200 안에 숨는다. 이 예제에서는 같은 화면에 SQL 11개(묶음 주소는 5개) | 화면이 많고 자주 바뀌는 앱, 여러 클라이언트가 서로 다른 필드를 원하는 API | 직접 확인(실험 1–5). 문서(graphql.org, GraphQL over HTTP 초안) |
| GraphQL 저장해 둔 쿼리 | 비싼 쿼리가 들어오지 않는다. `GET` + `ETag`로 HTTP 캐시를 쓴다(304, 181바이트) | 쿼리를 바꿀 때마다 등록해야 한다. 모르는 클라이언트가 쓰는 공개 API에는 못 쓴다(graphql.org) | 우리가 만든 앱만 쓰는 GraphQL | 직접 확인(실험 2). 문서(graphql.org) |
| gRPC | 주고받는 바이트가 작고(송수신 합계 702 대 묶음 주소 1,390, 본문만은 389 대 877) 역직렬화가 빠르다. `.proto`가 엄격한 계약이다. 스트리밍과 마감 시각이 기본으로 있다 | 브라우저에서 그대로 못 쓴다(gRPC-Web과 중계 서버 필요). 사람이 바로 읽을 수 없다. HTTP 캐시를 쓰지 않는다. 필드 번호 규칙을 어기면 오류 없이 데이터가 망가진다 | 내부 서비스 사이 통신, 많은 호출이 오가는 곳, 스트리밍 | 직접 확인(실험 1, 6, 7, 8). 문서(grpc.io, gRPC-Web) |

## 상황별 선택

| 상황 | 추천 | 이유 | 다른 선택이 나은 경우 | 근거 종류 |
|---|---|---|---|---|
| 공개 API(모르는 개발자가 쓴다) | REST | HTTP 캐시, 상태 코드, 요청 수 제한을 그대로 쓴다. 비싼 쿼리를 막을 장치가 덜 필요하다 | 사용자가 원하는 필드가 크게 달라 과다 조회가 문제가 될 때 GraphQL을 함께 둔다(GitHub) | 직접 확인(실험 2, 4, 5). 사례(GitHub) |
| 모바일 앱의 화면 조합 | 화면이 적으면 REST 묶음 주소, 화면이 많고 자주 바뀌면 GraphQL(저장해 둔 쿼리로) | 둘 다 요청 한 번이다(왕복 50ms에서 67.2–81.2ms). 차이는 "화면이 바뀔 때 누가 고치는가"다. 저장해 둔 쿼리를 쓰면 화면이 고르는 필드가 바뀔 때도 쿼리를 다시 등록해야 한다 | 네이티브 앱은 gRPC를 그대로 쓸 수 있다. 웹 앱(브라우저)이면 gRPC-Web과 변환 장치(Envoy 같은 중계 서버나 서버 안의 미들웨어)가 필요하다 | 직접 확인(실험 1, 2). 문서(gRPC-Web). 추측(화면 수, 팀, 변경 빈도로 고르는 기준) |
| 내부 서비스 사이 통신 | gRPC | 본문이 작고, 계약이 엄격하고, 마감 시각이 서버까지 전달된다 | 상대가 브라우저이거나 HTTP 캐시가 필요한 조회면 REST | 직접 확인(실험 6, 7). 문서(grpc.io). 20단계에서 다시 본다 |
| 실시간(이벤트가 생길 때마다 보내기) | 서버끼리는 gRPC 서버 스트리밍 | 첫 이벤트가 전체보다 먼저 온다(106ms). 마감과 취소가 있다 | 브라우저로 보내면 gRPC-Web(서버 스트리밍만), 또는 이 단계에서 다루지 않은 SSE, WebSocket | 직접 확인(실험 7). 문서(gRPC-Web README) |

"한 API에는 한 방식"일 필요는 없다. 공개 API는 REST로, 우리 앱의 화면은 GraphQL이나 묶음 주소로, 서비스 사이는 gRPC로 두는 식으로 섞을 수 있다. 섞으면 같은 규칙(권한, 오류, 시간 제한)을 방식마다 따로 맞춰야 한다. 이 예제는 그 규칙을 응용 계층 하나에 두고 표현 계층 세 개가 함께 불러 맞췄다.

## 실제 API는 어떻게 했나

| 서비스 | 선택한 방식 | 내 결론과 같은가, 다르다면 왜인가 | 출처 |
|---|---|---|---|
| GitHub | REST API와 GraphQL API를 함께 둔다. 문서는 GraphQL이 "요청한 데이터만 정확히" 돌려주고 여러 REST 요청을 요청 하나로 대신할 수 있다고 적는다. 예로 "팔로워 10명과 각 팔로워의 팔로워 10명"은 REST로 11번, GraphQL로 1번이라고 든다(문서의 예시다. 직접 재지 않았다). GraphQL은 요청 수 대신 점수로 제한한다(기본 사용자 한도는 한 시간에 5,000점이고 인증 방식에 따라 다르다. 한 요청에 노드 50만 개까지, 10초가 넘으면 끊음) | 같다. 실험 1의 "REST 10번 대 요청 1번"과 같은 모양이다. GitHub도 GraphQL의 비싼 쿼리를 점수와 노드 수로 막는다. 이 예제의 비용 제한과 같은 생각이다 | 문서: "Comparing GitHub's REST API and GraphQL API", "Rate limits and query limits for the GraphQL API"(2026-12-01에 읽음). GraphQL API는 로그인이 필요해 요청을 보내지 않았다 |
| GitHub REST(직접 확인) | 로그인하지 않은 `GET /repos/python/cpython` 한 번: 200, 본문 5,996바이트(gzip을 푼 크기), 맨 위 필드 86개. 요청 수 제한 헤더 `x-ratelimit-limit: 60`(로그인하지 않은 요청), `ETag`와 `Cache-Control: public, max-age=60, s-maxage=60` | 같다. 저장소 카드에 필요한 3개 필드(이름, 설명, 별 수)만 뽑아 이 PC에서 JSON으로 다시 만들면 103바이트다. REST의 과다 조회와, REST가 HTTP 캐시를 그대로 쓰는 모습이 함께 보인다 | 직접 확인(`external_check.py`, 2026-12-01 16:39 UTC, `external_results.txt`). 필드 수와 본문 크기는 GitHub가 바꿀 수 있다 |
| Shopify Admin API | REST Admin API를 2024년 10월 1일부터 "legacy"로 두고, 2025년 4월 1일부터 새 공개 앱은 GraphQL Admin API로만 만들게 했다 | 내 결론("공개 API는 REST")과 다르다. Shopify는 GraphQL Admin API의 주소에도 버전을 넣는다("GraphQL은 버전을 두지 않는다"의 반례). 추측: Shopify 앱은 상품, 주문, 재고처럼 서로 이어진 데이터를 화면마다 다르게 묶어 쓰고, 그 앱을 만드는 쪽이 등록된 개발자라서 GraphQL의 비용 제한과 인증을 전제로 할 수 있었다 | 문서: Shopify "REST Admin API reference"(2026-12-01에 읽음), "GraphQL Admin API reference"(2026-12-02에 읽음). 이유는 문서에 없다 |
| Google Cloud API(AIP-127) | gRPC로 정의하고, 각 메서드에 `google.api.http` 주석으로 HTTP 주소와 메서드를 붙여 REST/JSON으로도 부를 수 있게 한다(트랜스코딩). 양방향 스트리밍은 HTTP/1.1로 그대로 옮길 수 없어 예외로 하고, 그 경우 다른 방식의 메서드를 함께 두라고 적는다 | 설계 생각은 같다("gRPC로 정의하고, REST/JSON으로도 부를 수 있게"). AIP-127은 Google의 API 설계 지침이라, Google Cloud가 안에서 실제로 어떻게 배치했는지까지 보여 주지는 않는다. 이 예제는 트랜스코딩을 만들지 않고 HTTP 서버와 gRPC 서버를 따로 띄웠다 | 문서(설계 지침): AIP-127 "HTTP and gRPC Transcoding", 상태 Approved(2026-12-01에 읽음) |

- 위 비교는 공개 문서와 로그인하지 않은 `GET` 한 번만 근거로 했다. 회사가 그렇게 고른 이유가 문서에 없는 곳에는 "추측:"을 붙였다.

## 실제 사례

- GitHub 문서 "Comparing GitHub's REST API and GraphQL API": GraphQL은 요청한 데이터만 정확히, 미리 알 수 있는 모양으로 돌려주고, REST는 요청보다 많은 데이터를 정해진 모양으로 돌려준다고 적는다. 요청 수와 데이터가 줄어 모바일 앱 개발자에게 매력적이라고 적는다. 같은 문서는 두 API를 함께 제공하며 기능에 따라 한쪽에만 있는 경우도 있다고 적는다. 한 회사가 두 방식을 함께 운영하는 사례다. https://docs.github.com/en/rest/about-the-rest-api/comparing-githubs-rest-api-and-graphql-api
- grpc.io 블로그 "The state of gRPC in the browser": 브라우저 API로는 HTTP/2 프레임을 직접 다룰 수 없어서, 브라우저에서 HTTP/2 gRPC를 그대로 구현하는 것은 지금 불가능하다고 적는다. 그래서 gRPC-Web 형식과, 그것을 gRPC로 바꾸는 중계 서버(Envoy 등)를 반드시 둔다고 적는다. https://grpc.io/blog/state-of-grpc-web/
- 이 예제와 비교: 두 글 모두 장애 보고서가 아니라 설계 설명이다. 이 예제의 숫자(바이트, 시간)와 두 회사의 운영 숫자를 비교할 수는 없다.

## 할 수 있어야 하는 일 확인 (직접 쓰기)

질문 목록의 "1부를 마치면 할 수 있어야 하는 일"에는 이 단계에 딱 맞는 항목이 없다. 아래는 이 단계의 내용으로 정리한 확인 항목이다.

- [ ] 화면 하나를 보고, 자원 주소로 만들면 요청이 몇 번, 몇 차례 필요한지 세고, 왕복 지연이 있을 때 걸리는 시간을 어림할 수 있다.
- [ ] 같은 기능을 REST 묶음 주소, GraphQL, gRPC로 만들 때 서버가 새로 막아야 하는 것(비싼 쿼리, N+1, 필드마다 권한, 마감 시각)을 말할 수 있다.
- [ ] GraphQL 쿼리 하나의 깊이와 비용을 세고, 깊이 제한만으로 부족한 예를 들 수 있다.
- [ ] 같은 오류가 REST, GraphQL, gRPC에서 각각 어떤 모양으로 오는지 말할 수 있다.
- [ ] protobuf 필드를 지우거나 바꿀 때 지켜야 할 규칙(번호를 다시 쓰지 않기, `reserved`)과 GraphQL 필드를 지우는 순서(`@deprecated` 먼저)를 설명할 수 있다.
- [ ] 공개 API, 모바일 화면, 내부 서비스, 실시간 중 하나를 받으면 방식을 고르고, 다른 방식이 나은 경우를 함께 말할 수 있다.

## 아직 모르는 것

- GraphQL 필드마다 권한 확인이 만드는 추가 조회를 줄이는 방법. 요청 하나 안에서 권한 확인 결과를 기억하면 홈 화면의 SQL 11개가 줄 것이다. 기억한 결과가 다른 요청과 섞이지 않게 하는 방법은 확인하지 않았다.
- GraphQL에서 실제 비용과 맞는 비용 계산. 이 예제는 인자가 없는 목록을 10개로 쳤고, 저장소는 그 목록을 10개로 자르지 않는다. 실제 데이터 분포에 맞추는 방법(GitHub의 점수 계산 같은)은 만들지 않았다.
- GraphQL over HTTP 초안을 따르는 서버(`application/graphql-response+json`, 294, 422). strawberry 0.343.1은 따르지 않았고, 다른 서버 라이브러리는 확인하지 않았다.
- gRPC-Web과 Envoy 중계, gRPC 트랜스코딩(`google.api.http`)을 직접 띄워 보는 것. 이 단계는 문서로만 확인했다.
- 실제 모바일 네트워크(대역폭 제한, 손실, TLS 악수)에서의 차이. 이 단계의 지연은 중계기로 흉내 낸 고정 지연이다.
- GraphQL의 구독(subscription)과 SSE, WebSocket. 실시간은 gRPC 서버 스트리밍만 확인했다.
- 서비스 사이 gRPC에서 마감 시각을 다음 호출로 넘기는 것(deadline propagation). grpc.io 안내는 언어에 따라 기본으로 켜져 있거나(Java, Go) 직접 켜야 한다고(C++) 적는다. 파이썬은 확인하지 않았다. 20단계(서비스 간 통신)에서 다시 본다.

## 참고 답

> Q15: 같은 예제 데이터와 같은 화면을 한 PC에서 세 방식으로 가져와 비교했다. 한 방식이 늘 맞지는 않고, 누가 API를 쓰는지와 네트워크 왕복이 몇 번인지가 고르는 기준이었다. 회원 홈 화면을 자원 주소로 만들면 요청이 10번이고, 앞 응답을 봐야 다음 번호를 알아서 동시에 보내도 세 차례가 남았다. 왕복 50ms를 넣자 10번을 차례로 보내면 623.6–627.6ms, 동시에 보내도 216.6–220.1ms였고, 요청 한 번인 방식(묶음 주소, GraphQL, gRPC)은 62.4–81.2ms였다. 그래서 공개 API는 HTTP 캐시와 상태 코드를 그대로 쓰는 REST가 맞고, 우리 앱의 화면은 화면이 적으면 묶음 주소, 많고 자주 바뀌면 GraphQL이 맞다(화면 수와 변경 빈도로 고르는 기준은 추측이다). GraphQL을 고르면 비싼 쿼리(깊이 5인 쿼리도 목록을 겹치면 비용이 12,101이라 깊이 제한과 따로 비용 제한이 필요했다), N+1(책 50권에 SQL 51개, DataLoader로 2개), 필드마다 권한, 200 안에 숨는 오류를 서버가 직접 막아야 한다. `POST`라 HTTP 캐시가 어려워, 저장해 둔 쿼리를 `GET`으로 부르면 `ETag`와 304를 쓸 수 있었다. 서비스 사이 통신은 gRPC가 맞다. 주고받은 바이트가 묶음 주소의 약 절반(송수신 합계 702 대 1,390바이트, 본문만은 389 대 877)이고 마감 시각이 서버까지 전달됐다(마감 0.25초에 서버도 이벤트를 2개만 보냈다). 다만 브라우저는 gRPC를 그대로 쓸 수 없어 gRPC-Web과 중계 서버가 필요하고, protobuf 필드 번호를 다시 쓰면 오류 없이 다른 뜻으로 읽혔다. 세 방식을 섞어도 되며, 그때는 권한과 오류 규칙을 응용 계층 하나에 두고 방식마다 모양만 바꾼다.

## 참고 자료

- GraphQL over HTTP(초안, Stage 2): https://graphql.github.io/graphql-over-http/draft/ , 저장소 README: https://github.com/graphql/graphql-over-http
- GraphQL 명세: https://spec.graphql.org/
- graphql.org, Security: https://graphql.org/learn/security/
- graphql.org, Schema Design(Versioning): https://graphql.org/learn/schema-design/
- strawberry 문서, DataLoaders: https://strawberry.rocks/docs/guides/dataloaders
- grpc.io, Status codes: https://grpc.io/docs/guides/status-codes/
- grpc.io, Deadlines: https://grpc.io/docs/guides/deadlines/
- grpc.io 블로그, The state of gRPC in the browser: https://grpc.io/blog/state-of-grpc-web/
- gRPC-Web README: https://github.com/grpc/grpc-web
- gRPC 저장소, HTTP to gRPC Status Code Mapping: https://github.com/grpc/grpc/blob/master/doc/http-grpc-status-mapping.md
- googleapis, `google/rpc/code.proto`: https://github.com/googleapis/googleapis/blob/master/google/rpc/code.proto
- protobuf, Language Guide (proto 3): https://protobuf.dev/programming-guides/proto3/
- Google AIP-127, HTTP and gRPC Transcoding: https://google.aip.dev/127
- GitHub 문서, Comparing GitHub's REST API and GraphQL API: https://docs.github.com/en/rest/about-the-rest-api/comparing-githubs-rest-api-and-graphql-api
- GitHub 문서, Rate limits and query limits for the GraphQL API: https://docs.github.com/en/graphql/overview/rate-limits-and-query-limits-for-the-graphql-api
- Shopify, REST Admin API reference: https://shopify.dev/docs/api/admin-rest
- Shopify, GraphQL Admin API reference(Versioning): https://shopify.dev/docs/api/admin-graphql
- RFC 9110, HTTP Semantics(9.3.3 POST): https://www.rfc-editor.org/rfc/rfc9110
- RFC 9457, Problem Details for HTTP APIs: https://www.rfc-editor.org/rfc/rfc9457
- RFC 9111, HTTP Caching: https://www.rfc-editor.org/rfc/rfc9111
- 확인한 방법: 위 문서 원문을 내려받아 읽었다(2026-12-01. Shopify GraphQL 문서, graphql.org Schema Design, RFC 9110은 2026-12-02). 외부 서비스에는 로그인하지 않은 GitHub REST `GET` 한 번만 보냈다(`external_check.py`).
