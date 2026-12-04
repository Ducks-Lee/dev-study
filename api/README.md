# 백엔드 API 학습

API를 설계하고 운영할 때 여러 방식 중 하나를 고르고, 그 이유를 설명할 수 있게 되는 것이 목표다. 최종 목표 수준은 실무 2–3년차 백엔드 엔지니어가 갖춘 지식이다.

> 지식만으로 실무 경력을 대신할 수는 없다. 팀 협업과 실제 사용자 장애 대응은 혼자 하는 학습으로 재현할 수 없다. 이 학습은 그 밖의 부분을 최대한 직접 실험으로 채운다.

## 학습 구성: 세 묶음

학습은 세 묶음으로 나뉜다. 앞 묶음을 마쳐야 다음 묶음으로 넘어간다.

| 묶음 | 단계 | 마치면 할 수 있는 일 | 공부하는 방식 |
|---|---|---|---|
| 1부. 기본 설계 | 1–12 | API 하나를 처음부터 설계하고, 선택마다 이유를 설명한다 | 대부분 직접 구현하고 측정한다 |
| 2부. 신입 실무 | 13–17 | 신입 백엔드 개발자에게 흔히 맡기는 일(보안 점검, 배포와 복구, 부하 대비)을 직접 해 보고 결과물로 보여 준다 | 대부분 직접 구현하고 측정한다 |
| 3부. 2–3년차 심화 | 18–25 | 트래픽과 데이터가 커졌을 때 구조를 어떻게 바꿀지 설계하고 설명한다 | 작은 규모로 직접 실험하고, 실제 규모에서 생기는 일은 회사 사례로 확인한다 |

묶음마다 "할 수 있어야 하는 일" 목록이 있다. 목록은 [질문 목록](00-design-questions.md)의 묶음별 끝에 있다. 묶음을 마칠 때 목록의 일을 직접 해 보고, 해냈는지로 다음 묶음에 넘어갈지 정한다.

## 학습 방법

### 예제 서비스 하나를 계속 키운다

예제는 **도서 대여 서비스**다. 처음에는 책 목록을 보여 주는 API 하나로 시작한다. 단계마다 새 요구사항이 들어오고, 그때 생기는 고민이 그 단계의 주제가 된다.

예를 들면 이렇다.

- "책이 1만 권이 됐다" → 목록을 나눠서 보여 주는 방법 (7단계)
- "회원만 대여할 수 있다" → 인증과 권한 (6단계)
- "같은 책 한 권을 두 사람이 동시에 빌렸다" → 트랜잭션과 잠금 (5단계)

### 단계 하나를 공부하는 순서

1. 요구사항 하나를 추가하고, 지금 코드에서 무엇이 불편한지 적는다.
2. 방식 두 개 이상을 직접 구현해 본다.
3. 실제로 요청을 보내서 응답과 상태 코드를 기록한다. 걸린 시간이 비교 대상인 단계에서는 걸린 시간도 잰다(3단계는 재지 않음). 확인한 동작은 자동 시험으로 남긴다.
4. 공개된 실제 API(예: GitHub, Stripe)는 같은 문제를 어떻게 풀었는지 찾아 비교한다.
5. 각 방식으로 얻은 것과 포기한 것, 다른 방식이 더 나은 상황을 적는다.
6. [질문 목록](00-design-questions.md)의 "내 답"을 채운다. 아래 "직접 쓰는 칸"을 본다.

아래 두 단계는 성격이 달라서 순서를 바꿔 적용한다.

- 17단계(2부 마무리 과제): 방식 비교 대신, 설계 문서를 쓰고 검토를 받은 뒤 만들고 배포한다.
- 25단계(대규모 시스템 설계 사례): 직접 구현 대신, 회사 사례를 정리하고 설계 연습 문제를 푼다.

### 시험은 2단계부터 붙인다

자동 시험은 12단계까지 미루지 않는다. 2단계부터 응답을 자동으로 확인하는 시험을 붙이고, 5단계에서는 실제 PostgreSQL에 동시에 요청을 보내는 시험을, 6단계에서는 권한 시험을 더한다. 12단계는 그동안 쌓은 시험을 정리하고 부족한 곳을 채우는 단계다.

## 직접 쓰는 칸

정리 문서의 실험 코드, 측정 결과, 해석은 미리 채워 둔다. 대신 아래 칸은 비워 두고 학습하는 사람이 직접 쓴다. 읽기만 해서는 고르고 설명하는 힘이 생기지 않기 때문이다.

| 칸 | 언제 쓰나 |
|---|---|
| 실험 전 내 예상 | 실험 결과를 읽기 전에 |
| 한 줄 답 | 실험과 해석을 읽은 뒤. 다 쓰면 문서 끝의 "참고 답"과 비교한다 |
| [질문 목록](00-design-questions.md)의 "내 답" | 단계를 마친 뒤. 질문마다 "참고 답"이 따로 있다 |
| 묶음별 "할 수 있어야 하는 일" 확인 | 묶음을 마칠 때. 다음 묶음으로 넘어갈지 이 결과로 정한다 |

17단계(2부 마무리 과제)와 25단계의 설계 연습은 문제와 채점 기준만 준비되어 있다. 풀이는 학습하는 사람이 한다.

## 정리하는 형식

새 단계를 시작할 때 [정리 틀](_template.md)을 복사해서 `번호-주제.md`로 만든다. 번호는 두 자리로 쓴다. 예: `01-http-basics.md`.

"A를 골랐다"로 끝내지 않는다. 대신 이렇게 쓴다. "A를 고르면 무엇을 얻고 무엇을 포기하는가. 어떤 상황이면 B가 나은가."

결론마다 근거의 종류를 붙인다.

- 직접 확인: 직접 구현하거나 측정한 것
- 문서: 공식 문서, RFC 같은 표준 문서, 책에 있는 것
- 사례: 회사 기술 블로그나 장애 보고서에 있는 것
- 추측: 문서나 사례에서 이유가 나오지 않아서 내가 추론한 것. 가정한 상황도 여기에 넣는다

## 단순한 결론을 경계한다

아래 예처럼 "X면 무조건 Y" 식의 결론은 틀리기 쉽다. 선택 가이드를 쓸 때 다시 확인한다.

- REST 규칙을 지켰다고 좋은 API인 것은 아니다. 쓰는 사람이 헷갈리지 않고, 바꿔도 기존 사용자가 깨지지 않는 것이 더 중요하다.
- 토큰(JWT) 방식이 세션 방식보다 항상 나은 것은 아니다. 서버가 토큰의 서명과 만료 시각만 확인하는 방식이면, 발급한 토큰을 만료 전에 무효로 만들기 어렵다.
- 캐시를 붙이면 항상 빨라지는 것은 아니다. 캐시가 한꺼번에 비면 DB에 요청이 몰려 더 느려질 수 있다.
- 서비스를 잘게 나누면 항상 확장하기 쉬운 것은 아니다. 서비스 사이의 통신 실패와 데이터 일관성 문제가 새로 생긴다.

## 진행 상황

### 1부. 기본 설계

| 순서 | 주제 | 예제 서비스에 들어오는 요구사항 | 상태 |
|---|---|---|---|
| 0 | [선택 기준 질문 목록](00-design-questions.md) | | 준비됨 |
| 1 | [HTTP 기초](01-http-basics.md) | 책 목록을 보여 준다 | 정리 완료 |
| 2 | [자원 중심(REST) 주소 설계](02-rest-design.md) | 책을 등록, 수정, 삭제한다. 이때부터 자동 시험을 붙인다 | 정리 완료 |
| 3 | [입력 검증과 오류 응답](03-validation-errors.md) | 잘못된 값이 들어오면 이유를 알려 준다 | 정리 완료 |
| 4 | [코드 계층 나누기](04-layers.md) | 대여 규칙(한 사람당 최대 3권)이 생긴다 | 정리 완료 |
| 5 | [DB 연동과 트랜잭션](05-db-transactions.md) | 같은 책을 두 사람이 동시에 빌리면 안 된다. DB를 SQLite에서 PostgreSQL로 옮긴다 | 정리 완료 |
| 6 | [인증과 권한](06-auth.md) | 회원만 빌리고, 관리자만 책을 등록한다. 비밀번호를 안전하게 저장한다 | 정리 완료 |
| 7 | [목록 나누기, 필터, 정렬](07-pagination.md) | 책이 1만 권이 된다 | 정리 완료 |
| 8 | [문서화와 버전 관리](08-versioning.md) | 앱 개발자가 API를 쓰기 시작한다. 응답 형식을 바꿔야 한다 | 정리 완료 |
| 9 | [HTTP 캐시와 요청 수 제한](09-cache-ratelimit.md) | 같은 목록 조회가 반복되고, 요청을 지나치게 보내는 사용자가 생긴다 | 정리 완료 |
| 10 | [시간 제한, 재시도, 중복 요청 막기](10-resilience.md) | 연체료 결제를 외부 결제 서비스에 맡긴다 | 정리 완료 |
| 11 | [다른 API 방식과 비교](11-api-styles.md) | 앱 화면 하나에 여러 데이터를 한 번에 보내야 한다 | 정리 완료 |
| 12 | [시험 정리와 로그](12-tests-logging.md) | 그동안 쌓은 시험의 빈 곳을 채운다. 오류 원인을 기록으로 추적해야 한다 | 정리 완료 |

### 2부. 신입 실무

| 순서 | 주제 | 예제 서비스에 들어오는 요구사항 | 상태 |
|---|---|---|---|
| 13 | [API 보안 전체 점검](13-security.md) | 다른 회원의 대여 기록이 보인다는 신고가 들어온다 | 정리 완료 |
| 14 | [작업 큐와 메시지 큐](14-queues.md) | 반납 기한 알림 메일을 보낸다. 메일 발송 때문에 응답이 느려진다 | 정리 완료 |
| 15 | [배포, 자동화, 복구](15-deploy.md) | 서비스를 인터넷에 공개한다. 고칠 때마다 자동으로 시험하고 배포하며, 문제가 생기면 이전 버전으로 되돌린다 | 정리 완료 |
| 16 | [부하 시험과 장애 실험](16-load.md) | 신학기에 요청이 10배로 늘어난다. DB가 느려지는 상황에 대비한다 | 정리 완료 |
| 17 | [2부 마무리 과제](17-capstone.md) | 새 서비스(스터디룸 예약)를 설계 문서부터 써서 만들고 배포한다 | 문제와 채점 기준 준비(풀이는 직접) |

14단계의 "작업 큐"는 Python의 `async`/`await`와 다르다. `async`/`await`는 요청 하나를 처리하는 동안 기다리는 시간을 다른 요청에 쓰는 문법이다. 작업 큐는 오래 걸리는 일을 따로 저장해 두고 다른 프로세스가 나중에 처리하게 하는 구조다.

### 3부. 2–3년차 심화

| 순서 | 주제 | 예제 서비스에 들어오는 요구사항 | 공부하는 방식 | 상태 |
|---|---|---|---|---|
| 18 | [캐시 계층 설계](18-cache.md) | 인기 도서 조회가 DB를 압박한다 | 직접 실험 + 사례 | 정리 완료 |
| 19 | [DB 확장과 API](19-scale.md) | 읽기 요청이 DB 한 대로 감당이 안 된다 | 직접 실험 + 모의 계산 + 사례 | 정리 완료 |
| 20 | [서비스 분리와 서비스 간 통신](20-services.md) | 결제와 알림을 맡는 팀이 따로 생긴다 | 직접 실험 + 모의 계산 + 사례 | 정리 완료 |
| 21 | [여러 서비스에 걸친 데이터 일관성](21-consistency.md) | 대여, 결제, 포인트 적립이 서로 다른 서비스에서 처리된다 | 직접 실험 + 모의 계산 + 사례 | 정리 완료 |
| 22 | [이벤트 기반 설계](22-events.md) | 대여가 일어나면 여러 서비스가 각자 반응해야 한다 | 직접 실험 + 사례 | 정리 완료 |
| 23 | [운영 중 변경](23-changes.md) | 서비스를 멈추지 않고 DB 구조를 바꾸고 새 기능을 일부 사용자에게만 연다 | 직접 실험 + 사례 | 정리 완료 |
| 24 | [관측과 서비스 수준 목표](24-observe.md) | 여러 서비스 중 어디가 느린지 찾고, "얼마나 안정적이어야 하는가"를 숫자로 정한다 | 직접 실험 + 사례 | 정리 완료 |
| 25 | [3부 마무리 과제: 전국 도서관 통합 대여 서비스 설계](25-capstone.md) | 전국 도서관 통합 서비스로 커진다 | 규모 어림 계산, 구조 그림, 결정 기록, 두 회차 검토, 45분 설명 연습 | 문제와 채점 기준 준비(풀이는 직접) |
| 마지막 | [나만의 API 설계 가이드](99-my-api-guide.md) | 새 API를 만들 때 쓸 나만의 선택 기준과 점검 목록 | 직접 채우는 틀 | 틀 준비(직접 채우기) |

23단계에서 새 버전을 일부 사용자에게만 열 때는, 중단할지 판단하는 지표(오류 비율, 응답 시간)가 필요하다. 이 지표는 15단계에서 기본 지표를 만들 때 함께 정한다.

## 다른 주제 폴더와 이어지는 곳

| 이 폴더의 단계 | 함께 볼 곳 | 이어지는 내용 |
|---|---|---|
| 4. 코드 계층 나누기 | [디자인 패턴](../patterns/README.md) | 인터페이스로 계층을 나누는 방법 |
| 5. DB 연동과 트랜잭션 | [DB 3단계 트랜잭션](../db/03-transaction-and-concurrency.md) | 격리 수준, 잠금, 재시도, 쓰기 왜곡 |
| 7. 목록 나누기 | [DB 2단계 인덱스](../db/02-index-and-query-plan.md) | 커서 방식이 빠른 이유 |
| 19. DB 확장과 API | DB 8단계 복제, 9단계 분산 | DB 내부 구조(복제 방식, 샤딩, 일관성 모델)는 DB 폴더의 [8단계](../db/08-replication.md)와 [9단계](../db/09-distributed-db.md)에서, API에 미치는 영향(어디서 읽을지, 자기 쓰기 읽기 보장, 여러 샤드에 걸친 목록)은 이 폴더에서 다룬다 |

## 실험 환경

| 항목 | 선택 | 이유 |
|---|---|---|
| 언어 | Python 3.14 | 다른 주제 폴더의 예제와 같은 언어다 |
| 프레임워크 | FastAPI | 입력 검증과 OpenAPI 문서 생성을 기본으로 지원한다. 그래서 이 두 가지는 다른 도구 없이 다룰 수 있다 |
| DB | 1–2단계는 메모리, 3–4단계는 SQLite, 5단계부터 PostgreSQL(Docker) | 주소와 메서드만 보는 1–2단계는 DB가 필요 없어 메모리에 둔다. 3–4단계는 설치 없이 쓰는 SQLite로 저장을 시작하고(기본은 파일이 남지 않는 메모리 DB, 환경 변수 `BOOKS_DB`에 경로를 주면 파일에 저장), 동시성 실험이 필요한 5단계부터 실제 서버 DB를 쓴다 |

5단계에서 DB를 옮기는 방법은 이렇게 정한다.

- 데이터는 옮기지 않는다. 예제 데이터를 넣는 스크립트를 다시 실행해서 PostgreSQL에 새로 만든다.
- 테이블 구조는 이때부터 DB 구조 변경 도구(마이그레이션 도구, 예: Alembic)로 관리한다. 23단계의 무중단 구조 변경도 이 도구로 실험한다.
- DB 접속 코드는 4단계에서 나눈 DB 접근 계층 안에서만 바꾼다. 다른 계층이 바뀌지 않는지가 4단계 설계의 확인이 된다.

5단계부터 쓰는 PostgreSQL은 `api/lab/docker-compose.yml`로 띄운다. DB 폴더의 실험 환경이 이 컴퓨터의 5432, 5433, 5440–5442, 5450–5452, 5460, 5461번 포트를 쓰므로, 겹치지 않도록 프로젝트 이름은 `api-lab`, 이 컴퓨터 쪽 포트는 5470번을 쓴다. 이 포트는 이 컴퓨터(127.0.0.1)에서만 접속할 수 있게 열었다. 컨테이너 안에서 PostgreSQL은 기본 포트 5432번으로 돈다.

DB는 단계마다 서버용과 시험용 두 개를 쓴다.

| DB | 쓰는 곳 | 주소를 정하는 환경 변수 |
|---|---|---|
| `library` | 서버, `seed.py`, 직접 실행하는 `alembic` | `BOOKS_DATABASE_URL`. 기본값은 `postgresql://api:api@127.0.0.1:5470/library` |
| `library_test` | 시험, 실험(`experiment.py`, `pool_check.py`). 표를 비우고 표 구조를 오르내린다 | `BOOKS_TEST_DATABASE_URL`. 정하지 않으면 서버용 주소의 DB 이름 뒤에 `_test`를 붙인다. 없으면 시험이 처음 돌 때 자동으로 만든다 |
| `library_s06` | 6단계 서버, `setup_db.py`. 6단계는 표 구조가 달라(마이그레이션 0003) DB를 따로 쓴다 | `BOOKS_DATABASE_URL`. 6단계 기본값은 `postgresql://api:api@127.0.0.1:5470/library_s06` |
| `library_s06_test` | 6단계 시험과 실험 | 위와 같은 규칙(서버용 이름 뒤에 `_test`) |
| `library_s07` | 7단계 서버, `setup_db.py`. 7단계는 표 구조가 달라(마이그레이션 0004) DB를 따로 쓴다 | `BOOKS_DATABASE_URL`. 7단계 기본값은 `postgresql://api:api@127.0.0.1:5470/library_s07` |
| `library_s07_test` | 7단계 시험과 실험(실험은 책 100만 권을 넣었다가 끝날 때 비운다) | 위와 같은 규칙(서버용 이름 뒤에 `_test`) |
| `library_s08` | 8단계 서버, `setup_db.py`. 8단계는 표 구조가 달라(마이그레이션 0005, 계정에 고정한 API 버전) DB를 따로 쓴다 | `BOOKS_DATABASE_URL`. 8단계 기본값은 `postgresql://api:api@127.0.0.1:5470/library_s08` |
| `library_s08_test` | 8단계 시험(날짜 방식의 계정 고정 시험). 실험은 DB를 쓰지 않는다 | 위와 같은 규칙(서버용 이름 뒤에 `_test`) |
| `library_s09` | 9단계 서버, `setup_db.py`. 9단계는 표 구조가 달라(마이그레이션 0006, 책의 판 번호와 수정 시각, 요청 수 카운터 표) DB를 따로 쓴다 | `BOOKS_DATABASE_URL`. 9단계 기본값은 `postgresql://api:api@127.0.0.1:5470/library_s09` |
| `library_s09_test` | 9단계 시험과 실험(실험은 책을 100권까지 넣고, 요청 수 카운터 표를 비운다) | 위와 같은 규칙(서버용 이름 뒤에 `_test`) |
| `library_s10` | 10단계 서버, `setup_db.py`. 10단계는 표 구조가 달라(마이그레이션 0007, 0008, 0009: 결제 표, 멱등 키 표, 대여 기록 하나에 결제 하나, 결제 시도 번호와 사람 확인 상태) DB를 따로 쓴다 | `BOOKS_DATABASE_URL`. 10단계 기본값은 `postgresql://api:api@127.0.0.1:5470/library_s10` |
| `library_s10_test` | 10단계 시험과 실험(결제 표와 멱등 키 표를 비운다) | 위와 같은 규칙(서버용 이름 뒤에 `_test`) |
| `library_s11` | 11단계 서버(REST와 GraphQL 서버, gRPC 서버가 함께 쓴다), `setup_db.py`. 11단계는 비교용으로 따로 만든 작은 표 구조(`schema.sql`, 마이그레이션 도구를 쓰지 않음)라 DB를 따로 쓴다 | `BOOKS_DATABASE_URL`. 11단계 기본값은 `postgresql://api:api@127.0.0.1:5470/library_s11` |
| `library_s11_test` | 11단계 시험과 실험(표를 비우고 예제 데이터를 다시 넣는다) | 위와 같은 규칙(서버용 이름 뒤에 `_test`) |
| `library_s12` | 12단계 서버, `setup_db.py`. 표 구조는 10단계와 같다(마이그레이션 0009까지). 단계마다 DB를 따로 둔다는 규칙에 맞춰 따로 쓴다 | `BOOKS_DATABASE_URL`. 12단계 기본값은 `postgresql://api:api@127.0.0.1:5470/library_s12` |
| `library_s12_test` | 12단계 시험과 실험. 실험 2는 이 DB를 템플릿으로 `library_s12_exp_tpl`, `library_s12_exp_copy`를 만들었다가 지운다 | 위와 같은 규칙(서버용 이름 뒤에 `_test`) |
| `library_s13` | 13단계 서버, `setup_db.py`. 표 구조는 12단계와 같다(마이그레이션 0009까지). 단계마다 DB를 따로 둔다는 규칙에 맞춰 따로 쓴다 | `BOOKS_DATABASE_URL`. 13단계 기본값은 `postgresql://api:api@127.0.0.1:5470/library_s13` |
| `library_s13_test` | 13단계 시험. 13단계 실험은 DB를 쓰지 않는다 | 위와 같은 규칙(서버용 이름 뒤에 `_test`) |
| `library_s14` | 14단계 서버, 작업자, 스케줄러, `setup_db.py`. 14단계는 표 구조가 달라(마이그레이션 0010: 반납 기한, 알림 작업 표, 보냄 기록) DB를 따로 쓴다 | `BOOKS_DATABASE_URL`. 14단계 기본값은 `postgresql://api:api@127.0.0.1:5470/library_s14` |
| `library_s14_test` | 14단계 시험과 실험 | 위와 같은 규칙(서버용 이름 뒤에 `_test`) |
| `library_s15` | 15단계 서버를 컨테이너 없이 직접 띄울 때, `setup_db.py`. 표 구조는 14단계와 같다(마이그레이션 0010) | `BOOKS_DATABASE_URL`(또는 파일 경로 `BOOKS_DATABASE_URL_FILE`). 15단계 기본값은 `postgresql://api:api@127.0.0.1:5470/library_s15` |
| `library_s15_test` | 15단계 시험 | 위와 같은 규칙(서버용 이름 뒤에 `_test`) |
| `library_s16` | 16단계 서버를 컨테이너 없이 직접 띄울 때, `setup_db.py`. 표 구조는 15단계와 같다(마이그레이션 0010) | `BOOKS_DATABASE_URL`. 16단계 기본값은 `postgresql://api:api@127.0.0.1:5470/library_s16` |
| `library_s16_test` | 16단계 시험 | 위와 같은 규칙(서버용 이름 뒤에 `_test`) |
| `library_s18` | 18단계 서버를 컨테이너 없이 직접 띄울 때, `setup_db.py`. 표 구조는 16단계와 같다(마이그레이션 0010) | `BOOKS_DATABASE_URL`. 18단계 기본값은 `postgresql://api:api@127.0.0.1:5470/library_s18` |
| `library_s18_test` | 18단계 시험과 이 컴퓨터 실험(몰림 실험은 표를 읽지 않고 `pg_sleep`만 보낸다) | 위와 같은 규칙(서버용 이름 뒤에 `_test`) |
| `library_s19` | 19단계 서버를 컨테이너 없이 직접 띄울 때, `setup_db.py`. 표 구조는 18단계와 같다(마이그레이션 0010) | `BOOKS_DATABASE_URL`. 19단계 기본값은 `postgresql://api:api@127.0.0.1:5470/library_s19` |
| `library_s19_test` | 19단계 시험. 복제본 나누기 시험은 이 DB 안에 스키마 `stale19`(멈춘 복제본 흉내)를 만들었다가 지운다 | 위와 같은 규칙(서버용 이름 뒤에 `_test`) |
| `library_s19_shard0_test`, `library_s19_shard1_test` | 19단계 샤딩 실험(`python experiment.py sharding`). 실험마다 표를 지우고 다시 만든다 | 서버용 DB 이름 뒤에 `_shard0_test`, `_shard1_test` |
| `library_s20_split_rental_test`, `library_s20_split_payment_test`, `library_s20_split_notify_test` | 20단계 나눈 서비스의 저장소 시험(`test_split_pg.py`). 시험마다 표를 비운다. 20단계 실험은 api-lab이 아니라 자기 묶음(`books-split`)의 PostgreSQL을 쓴다 | 시험용 이름은 고정이다 |
| `library_s21_split_rental_test`, `library_s21_split_payment_test`, `library_s21_split_points_test`, `library_s21_split_notify_test` | 21단계 저장소 시험(`test_split_pg.py`, `test_consist_pg.py`). 시험마다 표를 비운다. 21단계 실험은 api-lab이 아니라 자기 묶음(`books-consist`)의 PostgreSQL을 쓴다 | 시험용 이름은 고정이다 |
| `library_s22_test`, `library_s22_split_rental_test`, `library_s22_split_payment_test`, `library_s22_split_points_test`, `library_s22_split_notify_test`, `library_s22_split_readmodel_test` | 22단계 시험(`test_events_pg.py`, `test_events_broker.py`와 21단계에서 가져온 시험). 시험마다 표를 비운다 | 시험용 이름은 고정이다 |
| `library_s22_exp_test`, `library_s22_split_exp_rental_test`, `library_s22_split_exp_readmodel_test`, `library_s22_split_exp_replay_test`, `library_s22_split_exp_payload_test` | 22단계 이 컴퓨터 실험(`python experiment.py order replay poison cache payload`). 실험마다 표를 비운다. 묶음 실험(check, mixed)은 자기 묶음(`books-events`)의 PostgreSQL을 쓴다 | 실험용 이름은 고정이다 |
| `library_s23_change_test` | 23단계 회원 서비스와 표 구조 바꾸기 시험(`test_changes_pg.py`). 시험마다 표(`members23`)를 지우고 다시 만든다. 23단계 실험은 api-lab이 아니라 자기 묶음(`books-changes`)의 PostgreSQL을 쓴다 | 서버용 DB 이름 뒤에 `_change_test` |
| `library_s23_test`, `library_s23_split_rental_test`, `library_s23_split_payment_test`, `library_s23_split_points_test`, `library_s23_split_notify_test`, `library_s23_split_readmodel_test` | 22단계에서 복사해 온 시험을 23단계 폴더에서 돌릴 때(전체 시험). 시험마다 표를 비운다 | 시험용 이름은 고정이다 |
| `library_s24_test`, `library_s24_split_rental_test`, `library_s24_split_payment_test`, `library_s24_split_points_test`, `library_s24_split_notify_test`, `library_s24_split_readmodel_test`, `library_s24_change_test` | 24단계 폴더에서 돌리는 시험(앞 단계에서 복사해 온 시험과 `test_observe_pg.py`). 시험마다 표를 비운다. 24단계 실험은 api-lab이 아니라 자기 묶음(`books-observe`)의 PostgreSQL을 쓴다 | 시험용 이름은 고정이다 |

시험용 주소가 서버용 주소와 같은 DB를 가리키면 시험은 시작하지 않고 멈춘다.

15단계의 운영 비슷한 묶음(`lab/s15_deploy/deploy/compose.yml`, 프로젝트 이름 `books-prod`)은 api-lab을 쓰지 않고 자기 PostgreSQL 컨테이너(DB `library`, 계정 `books`, 밖으로 열지 않음)를 따로 띄운다. 비밀번호는 `deploy/secrets/`의 파일이다(git에 넣지 않는다).

16단계의 부하 시험 묶음(`lab/s16_load/load/compose.yml`, 프로젝트 이름 `books-load`)도 자기 PostgreSQL 컨테이너를 따로 띄운다. 비밀 값과 부하 시험 회원의 비밀번호는 `load/secrets/`, k6 기록은 `load/out/`, 기능 스위치 파일은 `load/flags/`에 생긴다(셋 다 git에 넣지 않는다).

| 포트 | 쓰는 곳 |
|---|---|
| 5470 | 이 컴퓨터에서 api-lab PostgreSQL에 접속하는 포트 |
| 5432 | 컨테이너 안의 PostgreSQL 포트. 이 컴퓨터의 5432번은 DB 폴더의 PostgreSQL이 쓴다 |
| 8051 | 5단계 실험 스크립트가 띄우는 서버 |
| 8052 | 5단계 서버를 직접 띄울 때 |
| 8062 | 6단계 서버를 직접 띄울 때 |
| 8072 | 7단계 서버를 직접 띄울 때 |
| 8073 | 8단계 서버를 직접 띄울 때 |
| 8074 | 9단계 서버를 직접 띄울 때. 9단계 실험은 빈 포트를 골라 서버를 띄우므로 이 포트를 쓰지 않는다 |
| 8075 | 10단계 서버를 직접 띄울 때 |
| 8076 | 11단계 REST와 GraphQL 서버를 직접 띄울 때. 11단계 실험은 빈 포트를 골라 서버를 띄우므로 이 포트를 쓰지 않는다 |
| 50076 | 11단계 gRPC 서버를 직접 띄울 때(`BOOKS_GRPC_PORT`로 바꿀 수 있다). 실험과 시험은 빈 포트를 쓴다 |
| 8077 | 12단계 서버를 직접 띄울 때. 12단계 실험은 빈 포트를 골라 서버를 띄우므로 이 포트를 쓰지 않는다 |
| 8078 | 13단계 서버를 직접 띄울 때. 13단계 실험은 서버를 띄우지 않는다 |
| 8079 | 14단계 서버를 직접 띄울 때. 14단계 실험도 이 포트로 서버를 띄운다(실험 전에 직접 띄운 서버는 끈다) |
| 8081 | 18단계 서버를 직접 띄울 때. 18단계 실험은 이 포트를 쓰지 않는다(부하 묶음은 8454–8458) |
| 8082 | 19단계 서버를 직접 띄울 때. 19단계 실험은 이 포트를 쓰지 않는다(부하 묶음은 5490–5496) |
| 8175 | 10단계 가짜 결제 서비스(`fake_payment_server.py`)를 직접 띄울 때. 10단계 서버의 기본 결제 서비스 주소다. 10단계 실험과 시험은 빈 포트를 골라 가짜 결제 서비스를 띄우므로 이 두 포트를 쓰지 않는다 |
| 8177 | 12단계 가짜 결제 서비스를 직접 띄울 때. 12단계 서버의 기본 결제 서비스 주소다. 12단계 실험은 빈 포트를 쓴다 |
| 8178 | 13단계 가짜 결제 서비스를 직접 띄울 때. 13단계 서버의 기본 결제 서비스 주소다 |
| 8179 | 14단계 가짜 결제 서비스를 직접 띄울 때. 14단계 서버의 기본 결제 서비스 주소다 |
| 8279 | 14단계 가짜 메일 서버(`fake_smtp_server.py`). 14단계 서버와 작업자의 기본 메일 서버 주소이고, 14단계 실험도 이 포트를 쓴다. 실제 메일은 보내지 않는다 |
| 8080 | 15단계 서버를 컨테이너 없이 직접 띄울 때 |
| 8180, 8280 | 15단계 가짜 결제 서비스, 가짜 메일 서버를 직접 띄울 때 |
| 8443 | 15단계 운영 비슷한 묶음의 프록시(Caddy, HTTPS). 주소는 `https://localhost:8443`이고, 인증서는 Caddy가 만든 내 컴퓨터용 CA로 서명했다(`deploy/state/caddy-root.crt`를 믿게 해야 확인을 통과한다) |
| 8481–8484 | 15단계 묶음의 서버 네 대(blue1, blue2, green1, green2)를 프록시 없이 직접 부를 때. 배포 도구가 넘기기 전에 확인하고, 지표(`/metrics`)를 읽는다 |
| 8444 | 16단계 부하 시험 묶음의 프록시(Caddy, HTTPS). k6는 Docker 네트워크 안에서 프록시를 부르므로 이 포트는 사람이 확인할 때만 쓴다 |
| 8445–8448 | 16단계 묶음의 서버(app1–app4)를 프록시 없이 직접 부를 때(지표 읽기). app3, app4는 서버 네 대 실험(실험 5, 이름 wide)에서만 뜬다 |
| 5480 | 16단계 Toxiproxy 관리 API(장애 넣기) |
| 8454 | 18단계 캐시 실험 묶음(`books-cache`)의 프록시(Caddy, HTTPS). 사람이 확인할 때만 쓴다 |
| 8455–8458 | 18단계 묶음의 서버(app1–app4)를 프록시 없이 직접 부를 때(지표 읽기). 18단계 실험은 app1, app2만 띄운다 |
| 5481 | 18단계 Toxiproxy 관리 API(DB와 Redis에 장애 넣기). 5482–5489는 비워 둔다 |
| 5490 | 19단계 복제본 실험 묶음(`books-scale`)의 Toxiproxy 관리 API(주 DB, 복제본, Redis에 장애 넣기) |
| 5491, 5492, 5493 | 19단계 묶음의 주 DB, 복제본 replica1, replica2. 사람이 psql로 볼 때만 쓴다(계정 `books`, 비밀번호는 `load/secrets/db_password`). 실험은 `docker compose exec`로 접속한다 |
| 5494 | 19단계 묶음의 프록시(Caddy, HTTPS). 자기 쓰기 읽기 실험이 이 주소로 보낸다 |
| 5495–5496 | 19단계 묶음의 서버 app1, app2를 프록시 없이 직접 부를 때(지표 읽기). 5497–5499는 비워 둔다 |
| 5500 | 20단계 나눈 서비스 묶음(`books-split`)의 게이트웨이(Caddy, HTTP). `/api/*`만 대여 서비스로 보내고 `/internal/*`은 막는다 |
| 5501 | 20단계 묶음의 Toxiproxy 관리 API(대여 → 결제, 결제 → 가짜 대행사 사이에 장애 넣기) |
| 5502 | 20단계 묶음의 PostgreSQL(DB rental, payment, notify). 사람이 psql로 볼 때만 쓴다(비밀번호는 `split/secrets/`의 파일) |
| 5504, 5505, 5506 | 20단계 묶음의 대여 서비스, 결제 서비스, 가짜 결제 대행사를 게이트웨이 없이 직접 부를 때(실험의 숫자 읽기와 "게이트웨이를 거치지 않으면" 확인). 5503, 5507–5509는 비워 둔다 |
| 5510 | 21단계 일관성 실험 묶음(`books-consist`)의 게이트웨이(Caddy, HTTP). `/api/*`만 대여 서비스로 보내고 `/internal/*`은 막는다 |
| 5511 | 21단계 묶음의 Toxiproxy 관리 API(대여 → 결제, 결제 → 가짜 대행사, 실험 → 대여 사이에 장애 넣기) |
| 5512 | 21단계 묶음의 PostgreSQL(DB rental, payment, points, notify). 사람이 psql로 볼 때만 쓴다(비밀번호는 `split/secrets/`의 파일). 2단계 커밋 실험을 위해 `max_prepared_transactions=20` |
| 5514, 5515, 5516, 5518 | 21단계 묶음의 대여 서비스, 결제 서비스, 가짜 결제 대행사, 포인트 서비스를 게이트웨이 없이 직접 부를 때(실험의 숫자 읽기, 관리 주소) |
| 5517 | 21단계 묶음에서 응답을 잃게 할 수 있는 대여 서비스 입구(Toxiproxy). 중복 대여 실험이 쓴다. 5513, 5519는 비워 둔다 |
| 5520 | 22단계 이벤트 실험 묶음(`books-events`)의 게이트웨이(Caddy, HTTP). `/api/*`만 대여 서비스로 보내고 `/internal/*`은 막는다 |
| 5521, 5522 | 22단계 묶음의 Toxiproxy 관리 API, PostgreSQL(DB rental, payment, points, notify, readmodel. 사람이 psql로 볼 때만 쓴다. 비밀번호는 `split/secrets/`의 파일) |
| 5524, 5525, 5526, 5528 | 22단계 묶음의 대여 서비스(이벤트 목록 주소 `/internal/admin/events`), 결제 서비스, 가짜 결제 대행사, 포인트 서비스를 게이트웨이 없이 직접 부를 때 |
| 5527 | 22단계 묶음에서 응답을 잃게 할 수 있는 대여 서비스 입구(21단계와 같은 구성, 22단계 실험은 쓰지 않음). 5523, 5529는 비워 둔다 |
| 5530 | 23단계 운영 중 변경 묶음(`books-changes`)의 프록시(비율을 바꿀 수 있는 작은 프록시, `changes/router.py`). 비율은 `PUT /_router/weights`로 바꾼다 |
| 5531, 5532 | 23단계 묶음의 회원 서비스 파랑, 초록(판은 `BLUE_VERSION`, `GREEN_VERSION`으로 v1–v4). 카나리 판단은 초록의 `/metrics`를 읽는다 |
| 5533 | 23단계 묶음의 PostgreSQL(DB members). 사람이 psql로 볼 때와 실험이 표 구조를 바꿀 때 쓴다(비밀번호는 `changes/secrets/`의 파일) |
| 5540 | 24단계 관측 묶음(`books-observe`)의 게이트웨이(Caddy, HTTP). 22단계 게이트웨이에 더해 `/api/metrics`도 막고, 추적 구간을 만들고, 자기 지표를 묶음 안 포트 9180에서 낸다 |
| 5541, 5542 | 24단계 묶음의 Toxiproxy 관리 API, PostgreSQL(DB rental, payment, points, notify, readmodel. 비밀번호는 `split/secrets/`의 파일) |
| 5544, 5545, 5546, 5548 | 24단계 묶음의 대여 서비스, 결제 서비스, 가짜 결제 대행사, 포인트 서비스를 게이트웨이 없이 직접 부를 때. 5547은 응답을 잃게 할 수 있는 대여 입구(쓰지 않음), 5543은 비워 둔다 |
| 5549 | 24단계 묶음의 Jaeger 화면(추적 찾기, `http://127.0.0.1:5549`) |
| 5550 | 24단계 묶음의 Prometheus 화면(지표, 기록 규칙, 경보 `ALERTS`, `http://127.0.0.1:5550`) |
| 5551 | 24단계 실험 4의 가짜 부하 조정 주소(`slo` 프로필로만 뜬다). `POST /mode {"bad": 0.2, "rate": 50, "random": 0}` |
| 6390 | 18단계 api-lab Redis(`docker compose --profile cache up -d redis`로 필요할 때만 띄운다). 이 컴퓨터(127.0.0.1)에서만 접속한다. 계정 `api`(실습용 값), 기본 계정은 끈다. 키 이름은 환경마다 다르다(`books:<환경>:v1:`, 시험은 `library_s18_test`, 이 컴퓨터 실험은 `exp18`). db 폴더의 Redis(`lab-redis-1`)와 다른 컨테이너다 |
| 5770 | 14단계 RabbitMQ(`docker compose --profile broker up -d rabbitmq`로 필요할 때만 띄운다). 이 컴퓨터(127.0.0.1)에서만 접속한다. 큐 이름은 환경마다 다르다(`notify.<환경>.jobs`, 환경 이름은 `BOOKS_NOTIFY_ENV`, 기본은 DB 이름. 시험과 실험은 `library_s14_test`). 22단계 시험은 `s22test.*` 큐, 이 컴퓨터 실험은 교환기 `s22exp.rental.events`와 `s22exp.*` 큐를 만들었다가 지운다 |

| 하려는 일 | 명령 (`api/lab` 폴더에서) |
|---|---|
| 시작 | `docker compose up -d` |
| 접속(psql) | `docker compose exec postgres psql -U api -d library` |
| 정지(데이터는 남김) | `docker compose down` |
| 데이터까지 지우고 처음부터 | `docker compose down -v` |

`api/lab` 밖에서 다룰 때는 프로젝트 이름(`-p`)과 설정 파일 경로(`-f`)를 함께 준다. 예: 저장소 맨 위 폴더에서 `docker compose -p api-lab -f api/lab/docker-compose.yml down`. `-p`는 프로젝트 이름만 정하고 설정 파일을 찾아 주지는 않는다. 이름 없이 다른 폴더에서 `docker compose down`을 하면 그 폴더의 다른 컨테이너가 내려갈 수 있다.

19단계는 api-lab이 아니라 단계 폴더의 부하 묶음(`lab/s19_scale/load/`, 프로젝트 이름 `books-scale`)에서 PostgreSQL 주 DB와 읽기 전용 복제본 두 대를 함께 띄운다. 관찰할 현상은 복제본에 값이 늦게 반영되는 시간과, 그 사이에 API가 돌려주는 값이다. 샤딩 실험만 api-lab PostgreSQL 안의 시험용 DB 두 개를 쓴다.

20단계도 단계 폴더의 묶음(`lab/s20_services/split/`, 프로젝트 이름 `books-split`)에서 게이트웨이, 대여·결제·알림 서비스, 가짜 결제 대행사, Toxiproxy, RabbitMQ, PostgreSQL 한 대(서비스마다 DB와 계정 하나씩)를 띄운다. 관찰할 현상은 서비스 하나가 느려지거나 답하지 않을 때 다른 서비스와 상관없는 기능이 어떻게 되는지다. 저장소 시험만 api-lab PostgreSQL 안의 시험용 DB를 쓴다.

21단계도 단계 폴더의 묶음(`lab/s21_consistency/split/`, 프로젝트 이름 `books-consist`)을 쓴다. 20단계 묶음에 포인트 서비스와 그 DB를 더했다. 관찰할 현상은 대여, 결제, 포인트 적립이 세 DB에 걸칠 때 중간에 서비스를 멈추거나 프로세스를 죽여도 결국 네 곳(대여, 결제, 포인트, 가짜 대행사)의 기록이 맞는지다. 저장소 시험만 api-lab PostgreSQL 안의 시험용 DB를 쓴다.

22단계는 두 곳에서 잰다. 순서와 중복, 다시 처리하기, 독 메시지, 캐시 무효화 아웃박스, 이벤트에 담는 내용은 api-lab의 PostgreSQL, RabbitMQ, Redis를 이 컴퓨터의 프로세스에서 바로 쓴다(`docker compose -p api-lab --profile broker --profile cache up -d --wait`). 묶음을 띄우는 시간 없이 같은 이벤트 흐름을 여러 번 돌리기 위해서다. 구성 확인과 섞인 배포(이벤트 판 바꾸기)는 단계 폴더의 묶음(`lab/s22_events/split/`, 프로젝트 이름 `books-events`, 포트 5520–5528)을 쓴다. 21단계 묶음에 읽기 모델 서비스(`readmodel`)와 그 DB를 더했다.

23단계도 단계 폴더의 묶음(`lab/s23_changes/changes/`, 프로젝트 이름 `books-changes`, 포트 5530–5533)을 쓴다. 회원 서비스 두 대(파랑, 초록), 비율을 바꿀 수 있는 프록시, PostgreSQL 한 대다. 관찰할 현상은 요청을 받는 중에 표 구조를 바꿀 때 옛 판과 새 판의 오류, 표 구조 바꾸기가 다른 요청을 막는 시간, 카나리가 나쁜 판을 멈추는지다. 기능 플래그 실험은 묶음 없이 돈다. 시험은 api-lab PostgreSQL 안의 시험용 DB를 쓴다.

24단계도 단계 폴더의 묶음(`lab/s24_observe/split/`, 프로젝트 이름 `books-observe`, 포트 5540–5551)을 쓴다. 22단계 나눈 서비스 묶음에 OpenTelemetry 수집기, Jaeger(추적 저장과 화면), Prometheus(지표와 경보 규칙)를 더했다. 관찰할 현상은 추적만으로 느린 곳을 찾을 수 있는지, 표본 방식에 따라 남는 추적, 추적의 비용, 소진 속도 경보가 울리는 때, 메시지 쪽 조용한 고장의 경보다. 라벨 폭발 실험은 묶음 없이 돈다. 시험은 api-lab의 PostgreSQL과 RabbitMQ를 쓴다.

2부와 3부에서 필요한 도구(메시지 큐, 캐시 서버, 부하 시험 도구)는 해당 단계에서 추가한다.

### 예제 코드 실행 방법

예제 코드는 단계마다 `lab/s번호_주제/` 폴더에 따로 둔다. 예: `lab/s01_http_basics/`. 단계마다 폴더를 나누는 이유는, 앞 단계의 코드와 비교하며 무엇이 바뀌었는지 볼 수 있게 하려는 것이다.

처음 한 번은 `api/lab` 폴더에서 필요한 패키지를 설치한다. 가상환경 안이라면 `--user`를 뺀다.

```
python -m pip install --user -r requirements.txt
```

| 단계 | 하려는 일 | 명령 (해당 단계 폴더에서) |
|---|---|---|
| 1 | 표준 라이브러리 서버 실행 | `python raw_server.py 8001` |
| 1 | FastAPI 서버 실행 | `python -m uvicorn fastapi_app:app --port 8002 --http h11` |
| 1 | 두 서버를 비교하는 실험 (화면에 출력) | `python experiment.py` |
| 1 | 실험 결과를 파일로 저장 | `python experiment.py --out results.txt` |
| 2 | 동작 이름 주소 서버 실행 | `python -m uvicorn action_style_app:app --port 8011 --http h11` |
| 2 | 자원 중심 주소 서버 실행 | `python -m uvicorn resource_app:app --port 8012 --http h11` |
| 2 | 시험 실행 | `python -m unittest -v` |
| 2 | 멱등성과 주소 설계 실험 | `python experiment.py --out results.txt` |
| 2 | FastAPI 기본 405 응답 확인 | `python default_405_check.py` |
| 3 | 기본 오류 형식 서버 실행 | `python -m uvicorn default_app:app --port 8021 --http h11` |
| 3 | RFC 9457 오류 형식 서버 실행 | `python -m uvicorn problem_app:app --port 8022 --http h11` |
| 3 | 시험 실행 | `python -m unittest -v` |
| 3 | 오류 응답 비교 실험 (8021, 8022, 8023번 포트를 씀) | `python experiment.py --out results.txt` |
| 4 | 한 파일 구조 서버 실행 | `python -m uvicorn mixed_app:app --port 8041 --http h11` |
| 4 | 계층 구조 서버 실행 | `python -m uvicorn layered.main:app --port 8042 --http h11` |
| 4 | 중간안 서버 실행 | `python -m uvicorn thin.app:app --port 8043 --http h11` |
| 4 | 시험 실행 | `python -m unittest -v` |
| 4 | 세 구조 비교 실험 (서버를 띄우지 않음) | `python experiment.py --out results.txt` |
| 5 | PostgreSQL 띄우기 (`api/lab` 폴더에서. 아래 행부터는 단계 폴더에서) | `docker compose up -d` |
| 5 | 서버용 DB의 표 구조를 최신으로 올리기 | `python -m alembic upgrade head` |
| 5 | 서버용 DB에 예제 데이터 넣기 (표를 비우고 다시 넣음) | `python seed.py` |
| 5 | 서버 실행 (기본: 비관적 잠금) | `python -m uvicorn layered.main:app --port 8052 --http h11` |
| 5 | 시험 실행 (PostgreSQL이 없으면 DB 시험은 건너뜀. 시험 전용 DB를 비움) | `python -W ignore -m unittest -v` |
| 5 | 동시 대여와 N+1 실험 (8051번 포트를 씀, 약 1분 10초. 시험 전용 DB를 비움) | `python experiment.py --out results.txt` |
| 5 | 연결 묶음 크기 확인 (서버를 띄우지 않음. 시험 전용 DB를 비움) | `python pool_check.py --out pool_results.txt` |
| 6 | PostgreSQL 띄우기 (`api/lab` 폴더에서. 5단계와 같은 컨테이너. 아래 행부터는 단계 폴더에서) | `docker compose up -d` |
| 6 | 서버용 DB(`library_s06`)를 만들고 표 구조를 최신으로 올리기 | `python setup_db.py` |
| 6 | 예제 회원 비밀번호 정하기 (이 실습에서만 쓰는 값을 영문, 숫자, 기호로 직접 정한다. 아래 행의 `practice-only-pw`도 같은 값으로 바꾼다) | `$env:BOOKS_SEED_PASSWORD="practice-only-pw"` |
| 6 | 실습용 주소(`/_debug/reset`, `/_debug/stats`) 열기. 로그인 없이 표를 비우는 주소라 실습할 때만 켠다 | `$env:BOOKS_DEBUG_ROUTES="1"` |
| 6 | 서버 실행 (기본: 세션 방식, 남의 대여 기록은 404) | `python -m uvicorn layered.main:app --port 8062 --http h11` |
| 6 | 서버에 예제 데이터 넣기 (표를 비우고 다시 넣음) | `curl.exe -X POST http://127.0.0.1:8062/_debug/reset` |
| 6 | 로그인 | `curl.exe -i -X POST http://127.0.0.1:8062/auth/login -H "Content-Type: application/json" -d '{\"email\":\"minjun@example.com\",\"password\":\"practice-only-pw\"}'` |
| 6 | 시험 실행 (PostgreSQL이 없으면 DB 시험은 건너뜀. 시험 전용 DB를 비움) | `python -W ignore -m unittest -v` |
| 6 | 비밀번호 해시, 세션 대 JWT, 403 대 404 실험 (서버를 띄우지 않음, 약 1분. 시험 전용 DB를 비움) | `python experiment.py --out results.txt` |
| 6 | 쉰 뒤 argon2 시간이 늘어나는지 확인 (DB를 쓰지 않음, 약 15초) | `python sleep_check.py --out sleep_check.txt` |
| 7 | PostgreSQL 띄우기 (`api/lab` 폴더에서. 5단계와 같은 컨테이너. 아래 행부터는 단계 폴더에서) | `docker compose up -d` |
| 7 | 서버용 DB(`library_s07`)를 만들고 표 구조를 최신으로 올리기 | `python setup_db.py` |
| 7 | 실습용 주소 열기 (예제 데이터를 넣는 `/_debug/reset`을 쓰려면 필요하다. 실습할 때만 켠다) | `$env:BOOKS_DEBUG_ROUTES="1"` |
| 7 | 서버 실행 (6단계와 같은 환경 변수를 쓰고, 커서 서명 키 `BOOKS_CURSOR_SECRET`을 더 읽는다) | `python -m uvicorn layered.main:app --port 8072 --http h11` |
| 7 | 서버에 예제 데이터 넣기 (표를 비우고 책 4권과 예제 회원을 다시 넣음. 넣지 않으면 목록이 비어 있다) | `curl.exe -X POST http://127.0.0.1:8072/_debug/reset` |
| 7 | 커서 방식으로 첫 페이지 보기 (다음 페이지는 응답의 `next_cursor`나 Link 헤더 주소로) | `curl.exe -i "http://127.0.0.1:8072/books?page_size=2&sort=-created_at"` |
| 7 | 페이지 번호 방식으로 보기 (전체 개수 포함) | `curl.exe -i "http://127.0.0.1:8072/books?page=2&page_size=2&include_total=true"` |
| 7 | 시험 실행 (PostgreSQL이 없으면 DB 시험은 건너뜀. 시험 전용 DB를 비움) | `python -W ignore -m unittest -v` |
| 7 | OFFSET 대 커서, 인덱스, 개수 세기, 추가·삭제 중 넘기기 실험 (서버를 띄우지 않음, 약 1분. 시험 전용 DB에 책 100만 권을 넣었다가 비움) | `python experiment.py --out results.txt` |
| 8 | PostgreSQL 띄우기 (`api/lab` 폴더에서. 5단계와 같은 컨테이너. 아래 행부터는 단계 폴더에서) | `docker compose up -d` |
| 8 | 서버용 DB(`library_s08`)를 만들고 표 구조를 최신으로 올리기 | `python setup_db.py` |
| 8 | 실습용 주소 열기 (예제 데이터를 넣는 `/_debug/reset`을 쓰려면 필요하다. 실습할 때만 켠다) | `$env:BOOKS_DEBUG_ROUTES="1"` |
| 8 | 버전 방식 고르기 (`path` 기본, `header`, `date`, `none`. 정하지 않으면 `path`) | `$env:BOOKS_VERSIONING="path"` |
| 8 | 서버 실행 (7단계와 같은 환경 변수를 쓰고, `BOOKS_VERSIONING`을 더 읽는다) | `python -m uvicorn layered.main:app --port 8073 --http h11` |
| 8 | 서버에 예제 데이터 넣기 (표를 비우고 책 4권과 예제 회원을 다시 넣음. 넣지 않으면 목록이 비어 있다) | `curl.exe -X POST http://127.0.0.1:8073/_debug/reset` |
| 8 | 모양 1(배열)과 폐지 예고 헤더 보기 (path 방식) | `curl.exe -i "http://127.0.0.1:8073/v1/books?page_size=2"` |
| 8 | 모양 2(객체) 보기 (path 방식) | `curl.exe -i "http://127.0.0.1:8073/v2/books?page_size=2"` |
| 8 | 헤더로 버전 고르기 (`BOOKS_VERSIONING`을 `header`로 정하고 서버를 다시 켠 뒤) | `curl.exe -i http://127.0.0.1:8073/books -H "Api-Version: 2"` |
| 8 | 문서 보기 (브라우저로 열기) | `http://127.0.0.1:8073/docs` |
| 8 | 시험 실행 (PostgreSQL이 없으면 DB 시험은 건너뜀. 시험 전용 DB를 비움) | `python -W ignore -m unittest -v` |
| 8 | 문서 대조, 버전 방식, 하위 호환, 폐지 예고 실험 (서버와 DB를 쓰지 않음, 몇 초) | `python experiment.py --out results.txt` |
| 8 | 문서를 바꾼 뒤 고정 파일 다시 만들기 (`git diff`로 바뀐 곳을 검토한다) | `python dump_openapi.py` |
| 8 | 외부 API 관찰 (인터넷 필요. GitHub과 Google에 인증 없는 GET 6번) | `python external_check.py --out external_results.txt` |
| 9 | PostgreSQL 띄우기 (`api/lab` 폴더에서. 5단계와 같은 컨테이너. 아래 행부터는 단계 폴더에서) | `docker compose up -d` |
| 9 | 서버용 DB(`library_s09`)를 만들고 표 구조를 최신으로 올리기 (접속 오류가 나면 몇 초 뒤 다시 실행) | `python setup_db.py` |
| 9 | 실습용 주소 열기 (예제 데이터를 넣는 `/_debug/reset`을 쓰려면 필요하다. 실습할 때만 켠다) | `$env:BOOKS_DEBUG_ROUTES="1"` |
| 9 | 요청 수 제한을 작게 정하기 (429를 직접 보려고. 기본은 `token_bucket:120/60`) | `$env:BOOKS_RATE_LIMIT="fixed:5/60"` |
| 9 | 서버 실행 (8단계와 같은 환경 변수를 쓰고, 캐시와 요청 수 제한 설정을 더 읽는다. 목록은 `layered/main.py` 머리말. 버전 방식은 8단계의 `BOOKS_VERSIONING`을 그대로 읽고, 정하지 않으면 `path`다. 예제 회원으로 로그인해 고치기까지 해 보려면 6단계 행의 `BOOKS_SEED_PASSWORD`도 정한다. `--no-proxy-headers`는 uvicorn이 `X-Forwarded-For`로 클라이언트 주소를 바꾸지 못하게 한다. 끄지 않으면 같은 컴퓨터에서 이 헤더를 써 넣어 요청 수 제한을 피할 수 있다. 프록시 뒤에 둘 때는 앱의 trusted 방식(`BOOKS_CLIENT_IP=trusted`, `BOOKS_TRUSTED_PROXIES`) 하나만 쓴다) | `python -m uvicorn layered.main:app --port 8074 --http h11 --no-proxy-headers` |
| 9 | 서버에 예제 데이터 넣기 (표를 비우고 책 4권과 예제 회원을 다시 넣음. 넣지 않으면 목록이 비어 있다) | `curl.exe -X POST http://127.0.0.1:8074/_debug/reset` |
| 9 | 책 한 권 읽기 (응답의 `ETag` 값을 다음 행에 쓴다) | `curl.exe -i http://127.0.0.1:8074/v2/books/1` |
| 9 | 같은 판이면 304 받기 (`v1-...`를 받은 `ETag` 값으로 바꾼다. 큰따옴표도 값의 일부라서 PowerShell 5.1에서는 작은따옴표 안에 `\"`로 쓴다. PowerShell 7.3 이상은 외부 명령에 인수를 넘기는 방식이 달라 이 따옴표가 그대로 맞는지 확인하지 않았다) | `curl.exe -i http://127.0.0.1:8074/v2/books/1 -H 'If-None-Match: \"v1-...\"'` |
| 9 | 429 보기 (`fixed:5/60`으로 켰다면 한 60초 칸에 5번까지 200. 위 행들의 요청도 같은 칸에서 세므로, 서버를 켠 직후 바로 보내야 6번째부터 429다. 그렇지 않으면 더 일찍 429가 나온다) | `foreach ($i in 1..7) { curl.exe -s -o NUL -w "%{http_code}\n" http://127.0.0.1:8074/v2/books/1 }` |
| 9 | 시험 실행 (PostgreSQL이 없으면 DB 시험은 건너뜀. 시험 전용 DB를 비움) | `python -W ignore -m unittest -v` |
| 9 | 캐시와 요청 수 제한 실험 (빈 포트에 서버를 띄움, 약 3분. 시험 전용 DB를 비움. 결과 파일은 UTF-8로 쓴다. 화면에 한글이 깨지면 아래의 `PYTHONIOENCODING` 설정을 먼저 한다) | `python experiment.py --out results.txt` |
| 9 | 문서를 바꾼 뒤 고정 파일 다시 만들기 | `python dump_openapi.py` |
| 9 | 외부 API 관찰 (인터넷 필요. GitHub에 인증 없는 GET 3번, Cloudflare에 1번. 결과 파일을 먼저 쓰고 화면에 보여 준다) | `python external_check.py --out external_results.txt` |
| 10 | PostgreSQL 띄우기 (`api/lab` 폴더에서. 5단계와 같은 컨테이너. 아래 행부터는 단계 폴더에서) | `docker compose up -d` |
| 10 | 서버용 DB(`library_s10`)를 만들고 표 구조를 최신으로 올리기 (접속 오류가 나면 몇 초 뒤 다시 실행) | `python setup_db.py` |
| 10 | 위 행이 "같은 대여 기록에 failed 가 아닌 결제가 둘 이상" 오류로 멈췄을 때 (앞선 실습의 결제가 남은 실습 DB에서만. 서버용 DB의 결제 기록을 지운 뒤 위 행을 다시 실행한다. 표 구조를 올리지 않은 채로는 서버가 "마이그레이션 0009가 아니다" 또는 "인덱스가 없다"는 오류로 뜨지 않는다) | `docker compose -p api-lab -f ../docker-compose.yml exec -T postgres psql -U api -d library_s10 -c "TRUNCATE idempotency_keys, payments"` |
| 10 | 가짜 결제 서비스 띄우기 (터미널을 하나 더 열어 단계 폴더에서. 서버보다 먼저 띄운다. 실제 결제 서비스에는 보내지 않는다) | `python fake_payment_server.py --port 8175` |
| 10 | 실습용 주소 열기 (`/_debug/reset`, `/_debug/reconcile`을 쓰려면 필요하다. 실습할 때만 켠다) | `$env:BOOKS_DEBUG_ROUTES="1"` |
| 10 | 예제 회원 비밀번호 정하기 (6단계 행과 같다. 이 실습에서만 쓰는 값을 직접 정하고, 아래 행의 `practice-only-pw`도 같은 값으로 바꾼다) | `$env:BOOKS_SEED_PASSWORD="practice-only-pw"` |
| 10 | 서버 실행 (9단계와 같은 환경 변수를 쓰고, 결제 설정을 더 읽는다. 목록은 `layered/main.py` 머리말. 결제 설정이 틀리면(빈 문자열, 0, 음수 포함) 서버가 뜨지 않는다. `--no-proxy-headers`는 9단계와 같은 이유로 둔다) | `python -m uvicorn layered.main:app --port 8075 --http h11 --no-proxy-headers` |
| 10 | 서버에 예제 데이터 넣기 (표를 비우고 책 4권과 예제 회원을 다시 넣음. 결제 번호가 1부터 다시 시작하므로 가짜 결제 서비스도 다음 행으로 함께 비운다) | `curl.exe -X POST http://127.0.0.1:8075/_debug/reset` |
| 10 | 가짜 결제 서비스 비우기 (결제 기록과 장애 모드를 처음으로 되돌림) | `curl.exe -X POST http://127.0.0.1:8175/_control/reset` |
| 10 | 로그인 (응답의 `access_token` 값을 아래 행의 `<토큰>` 자리에 쓴다) | `curl.exe -s -X POST http://127.0.0.1:8075/v2/auth/login -H "Content-Type: application/json" -d '{\"email\":\"minjun@example.com\",\"password\":\"practice-only-pw\"}'` |
| 10 | 책 빌리기 (응답의 `id`가 대여 번호다. 처음이면 1) | `curl.exe -s -X POST http://127.0.0.1:8075/v2/rentals -H "Authorization: Bearer <토큰>" -H "Content-Type: application/json" -d '{\"book_id\":1}'` |
| 10 | 연체료 결제 (같은 명령을 한 번 더 보내면 같은 결제가 `Idempotent-Replayed: true`와 함께 온다. `amount`만 바꿔 보내면 422. `Idempotency-Key`만 바꿔 보내면 같은 연체료라 409 `payment-already-exists`와 이미 있는 결제의 `payment_url`이 온다) | `curl.exe -i -X POST http://127.0.0.1:8075/v2/payments -H "Authorization: Bearer <토큰>" -H "Idempotency-Key: try-1" -H "Content-Type: application/json" -d '{\"rental_id\":1,\"amount\":1500}'` |
| 10 | 다른 책 하나 더 빌리기 (연체료 하나에 결제 하나라서, 두 번째 결제 실습에는 대여 기록이 따로 필요하다. 처음부터 따라 했다면 대여 번호는 2) | `curl.exe -s -X POST http://127.0.0.1:8075/v2/rentals -H "Authorization: Bearer <토큰>" -H "Content-Type: application/json" -d '{\"book_id\":2}'` |
| 10 | 가짜 결제 서비스를 "결제하고 응답을 버림" 모드로 한 번만 바꾸기 (그다음 아래 행으로 대여 2를 결제하면, 첫 시도는 응답 없이 끊기고 같은 결제 서비스 키로 다시 보내 201, `attempts: 2`가 된다. 결제 서비스의 결제는 한 번이다. 202와 `status: unknown`을 보려면 서버를 켜기 전에 `$env:BOOKS_PAYMENT_RETRY="none:1"`로 재시도를 끈다) | `curl.exe -X POST http://127.0.0.1:8175/_control/config -d '{\"mode\":\"drop_after_charge\",\"fail_times\":1}'` |
| 10 | 두 번째 대여 기록 결제 | `curl.exe -i -X POST http://127.0.0.1:8075/v2/payments -H "Authorization: Bearer <토큰>" -H "Idempotency-Key: try-2" -H "Content-Type: application/json" -d '{\"rental_id\":2,\"amount\":1500}'` |
| 10 | 대조 작업 한 번 돌리기 (`min_age=0`은 방금 만든 결제도 본다. `min_age`를 주지 않으면 설정값 `BOOKS_RECONCILE_MIN_AGE`(기본값 30초)보다 오래된 결제만 본다. 재시도를 끄고 202를 받았다면 `succeeded: 1`이 나온다. 결제 서비스에서 찾지 못한 결제는 `not_found`로 세고 unknown으로 둔다. 금액이 다르면 `mismatched`로 세고 review(사람 확인)로 보낸다. 10번 연속 묻지 못한 결제도 review로 보내며, 이번에 review로 보낸 수가 `review`다) | `curl.exe -X POST "http://127.0.0.1:8075/_debug/reconcile?min_age=0"` |
| 10 | 시험 실행 (PostgreSQL이 없으면 DB 시험은 건너뜀. 시험 전용 DB를 비움) | `python -W ignore -m unittest -v` |
| 10 | 시간 제한, 재시도, 멱등 키 실험 (빈 포트에 서버와 가짜 결제 서비스를 띄움, 약 2분 10초. 시험 전용 DB를 비움. 결과 파일은 UTF-8로 쓴다) | `python experiment.py --out results.txt` |
| 10 | 대조 작업을 명령줄에서 한 번 돌리기 (서버와 같은 환경 변수를 읽는다. `BOOKS_RECONCILE_MIN_AGE`(기본값 30초)보다 오래된 결제만 본다. 출력 칸은 위 행과 같다) | `python reconcile.py` |
| 10 | 문서를 바꾼 뒤 고정 파일 다시 만들기 | `python dump_openapi.py` |
| 11 | PostgreSQL 띄우기 (`api/lab` 폴더에서. 5단계와 같은 컨테이너. 아래 행부터는 단계 폴더에서) | `docker compose up -d` |
| 11 | 서버용 DB(`library_s11`)를 만들고 표와 예제 데이터 넣기 (다시 실행하면 데이터를 처음 상태로 되돌린다. 접속 오류가 나면 몇 초 뒤 다시 실행) | `python setup_db.py` |
| 11 | 토큰 서명 키 정하기 (서버 두 개와 토큰 만들기가 같은 값을 써야 한다. 32바이트 이상. 이 실습에서만 쓰는 값을 직접 정한다) | `$env:BOOKS_JWT_SECRET="practice-only-secret-0123456789abcdef"` |
| 11 | REST와 GraphQL 서버 실행 (설정 목록은 `library/config.py` 머리말. 틀린 값이면(빈 문자열 포함) 서버가 뜨지 않는다) | `python -m uvicorn library.main:app --port 8076 --http h11 --no-proxy-headers` |
| 11 | gRPC 서버 실행 (터미널을 하나 더 열어 단계 폴더에서. 위 행과 같은 `BOOKS_JWT_SECRET`을 정한 뒤 띄운다. 두 서버는 서로 기다리지 않으므로 어느 쪽을 먼저 띄워도 된다) | `python -m library.grpc_main` |
| 11 | 1번 회원의 토큰 만들기 (출력된 값을 아래 행의 `<토큰>` 자리에 쓴다. 로그인 주소는 이 단계에 없다) | `python make_token.py 1` |
| 11 | 홈 화면 묶음 주소(REST) | `curl.exe -s http://127.0.0.1:8076/screens/home/1 -H "Authorization: Bearer <토큰>"` |
| 11 | 같은 화면을 GraphQL로 (저장해 둔 쿼리 `home`을 GET으로 부른다. 쿼리 글은 `library/graphql_api.py`의 `HOME_QUERY`) | `curl.exe -s "http://127.0.0.1:8076/graphql/persisted/home?variables=%7B%22id%22:1,%22limit%22:5%7D" -H "Authorization: Bearer <토큰>"` |
| 11 | GraphQL 쿼리를 직접 보내기 (공개 데이터라 토큰이 없어도 된다) | `curl.exe -s http://127.0.0.1:8076/graphql -H "Content-Type: application/json" -d '{\"query\":\"{ books(first: 3) { title author { name } } }\"}'` |
| 11 | 같은 화면을 gRPC로 (파이썬 클라이언트. `grpcurl` 같은 도구는 서버 반영(reflection)을 켜지 않아 `library/library.proto`를 함께 줘야 한다) | `python -c "import grpc; from library import library_pb2 as pb, library_pb2_grpc as g; s=g.LibraryServiceStub(grpc.insecure_channel('127.0.0.1:50076')); print(s.GetHomeScreen(pb.GetHomeScreenRequest(member_id=1), metadata=[('authorization','Bearer <토큰>')], timeout=5))"` |
| 11 | 시험 실행 (PostgreSQL이 없으면 DB 시험은 건너뜀. 시험 전용 DB를 비움) | `python -W ignore -m unittest -v` |
| 11 | 세 방식 비교 실험 (빈 포트에 서버 두 개를 띄움, 마지막 실행에서 3분 33초. 시험 전용 DB를 비움. 결과 파일은 UTF-8로 쓴다) | `python experiment.py --out results.txt` |
| 11 | 실제 공개 API 확인 (GitHub REST API에 로그인하지 않은 GET 한 번. 인터넷 필요) | `python external_check.py --out external_results.txt` |
| 11 | `library.proto`를 고친 뒤 파이썬 코드 다시 만들기 | `python gen_proto.py` |
| 12 | PostgreSQL 띄우기 (`api/lab` 폴더에서. 5단계와 같은 컨테이너. 아래 행부터는 단계 폴더 `s12_tests_logging`에서) | `docker compose up -d` |
| 12 | 이 단계에서 더한 도구 설치 (coverage) | `python -m pip install -r ../requirements.txt` |
| 12 | 서버용 DB(`library_s12`)를 만들고 표 구조를 최신으로 올리기 | `python setup_db.py` |
| 12 | 가짜 결제 서비스 띄우기 (터미널을 하나 더 열어 단계 폴더에서) | `python fake_payment_server.py --port 8177` |
| 12 | 서버 실행 (10단계 행과 같은 환경 변수를 읽는다. `--log-config`가 로그를 JSON 한 줄로 표준 오류에 쓰게 한다. 빼면 이 서비스의 로그가 남지 않는다(처리하지 못한 예외만 파이썬 기본 동작으로 문장 한 줄이 표준 오류에 나온다). `--no-access-log`는 uvicorn의 접근 로그를 끄고 앱의 접근 로그(요청 번호, 주소 틀)만 남긴다) | `python -m uvicorn layered.main:app --port 8077 --http h11 --no-proxy-headers --no-access-log --log-config log_config.json` |
| 12 | 요청 번호 보기 (기본은 서버가 번호를 새로 만들어 응답 헤더 `X-Request-ID`로 돌려준다. 서버 로그의 그 요청 줄마다 같은 값이 `request_id`로 남는다. 보낸 값을 그대로 쓰게 하려면 서버를 `BOOKS_TRUST_REQUEST_ID=1`로 띄운다(번호를 붙여 주는 믿는 프록시 뒤에서만). 그때도 규칙(첫 글자는 영문이나 숫자, 나머지는 영문, 숫자, `. _ : -`, 1–64자)에 맞지 않으면 새로 만든다) | `curl.exe -i http://127.0.0.1:8077/v2/books/999 -H "X-Request-ID: my-test-1"` |
| 12 | 빠른 시험 묶음 (단위와 응용 계층, 몇 초) | `python -W ignore run_tests.py unit` |
| 12 | 커밋 전 묶음 (unit + 메모리 저장소 API 시험, DB 없이) | `python -W ignore run_tests.py fast` |
| 12 | 느린 묶음 (PostgreSQL, 동시성, 계약. 시험 전용 DB를 비움) | `python -W ignore run_tests.py slow` |
| 12 | 시험 종류별 개수 표 (돌리지 않음) | `python run_tests.py inventory` |
| 12 | 시험 모두 (`run_tests.py all`과 같다) | `python -W ignore -m unittest` |
| 12 | coverage 보고서 (실행 안 된 줄 번호까지. `--source=.`로 폴더 전체를 재야 시험이 불러오지 않은 파일도 0%로 나온다. 보고서에서는 시험 파일을 빼고 본다) | `python -m coverage run --branch --source=. run_tests.py all; python -m coverage report -m --omit="test_*,experiment.py,run_tests.py"` |
| 12 | 시험 정리와 로그 실험 (빈 포트에 서버와 가짜 결제 서비스를 띄움. 시험 전용 DB를 비움. 결과 파일은 UTF-8로 쓴다) | `python experiment.py --out results.txt` |
| 12 | 대조 작업을 명령줄에서 (JSON 로그를 표준 오류에. 실행 한 번에 `reconcile-`로 시작하는 요청 번호 하나) | `python reconcile.py` |
| 13 | PostgreSQL 띄우기 (`api/lab` 폴더에서. 5단계와 같은 컨테이너. 아래 행부터는 단계 폴더 `s13_security`에서) | `docker compose up -d` |
| 13 | 이 단계에서 바꾸거나 더한 패키지 설치 (PyJWT 2.15.1, bandit, pip-audit) | `python -m pip install -r ../requirements.txt` |
| 13 | 서버용 DB(`library_s13`)를 만들고 표 구조를 최신으로 올리기 | `python setup_db.py` |
| 13 | 예제 데이터 넣기 (표를 비우고 책 4권과 예제 회원 3명을 다시 넣음. 13단계부터 `/_debug/reset`은 관리자 토큰이 있어야 하므로 처음 데이터는 이 명령으로 넣는다. 예제 회원 비밀번호는 이 실습에서만 쓰는 값으로 정한다) | `$env:BOOKS_SEED_PASSWORD="<이 실습에서만 쓰는 값>"; python setup_db.py --seed` |
| 13 | 가짜 결제 서비스 띄우기 (터미널을 하나 더 열어 단계 폴더에서) | `python fake_payment_server.py --port 8178` |
| 13 | 서버 실행 (12단계 행과 같은 환경 변수에 더해 `BOOKS_MAX_BODY_BYTES`(본문 상한, 기본 65536), `BOOKS_CORS_ORIGINS`(허용할 출처 목록, 기본 없음), `BOOKS_DOCS`(`public` 기본, `off`)를 읽는다. `BOOKS_PAYMENT_URL`은 내 컴퓨터가 아닌 주소면 https만 받고 계정·비밀번호가 든 주소는 받지 않는다. `BOOKS_DEBUG_ROUTES=1`로 연 실습용 주소는 관리자 토큰이 있어야 쓴다) | `python -m uvicorn layered.main:app --port 8078 --http h11 --no-proxy-headers --no-access-log --log-config log_config.json` |
| 13 | 남의 영수증 열어 보기 (`$a`, `$b`는 회원 A, B로 로그인해 받은 접근 토큰. 회원 A의 대여 번호로 회원 B가 부르면 없는 번호와 같은 404) | `curl.exe -i http://127.0.0.1:8078/v2/rentals/1/receipt -H "Authorization: Bearer $b"` |
| 13 | 권한 행렬 점검 (메모리 저장소로 앱을 만들어 네 사람 × 모든 주소와 경계 번호. 서버를 띄우지 않는다. 위반이 있으면 종료 코드 1) | `python access_check.py` |
| 13 | 권한 행렬과 HTTP 보안 설정 시험 | `python -W ignore -m unittest test_access_matrix test_security_http -v` |
| 13 | 정적 분석 (결과는 13단계 정리의 판정과 함께 본다) | `python -m bandit -r layered problems.py reconcile.py` |
| 13 | 의존 패키지의 알려진 취약점 (PyPI 취약점 정보를 조회한다. 보내는 것은 패키지 이름과 버전. 한글 주석 때문에 `PYTHONUTF8`이 필요하다) | `$env:PYTHONUTF8="1"; python -m pip_audit -r ../requirements.txt --no-deps --disable-pip` |
| 13 | 저장소 안 비밀 값 찾기 (이 컴퓨터에서만 돈다. 찾은 값은 앞 4글자와 길이만 보여 준다) | `python secret_scan.py` |
| 13 | 시험 모두 | `python -W ignore -m unittest` |
| 13 | API 보안 점검 실험 (메모리 저장소, 서버를 띄우지 않음. 실험 4의 pip-audit는 인터넷이 필요하다) | `python experiment.py --out results.txt` |
| 14 | PostgreSQL 띄우기 (`api/lab` 폴더에서. 5단계와 같은 컨테이너. 아래 행부터는 단계 폴더 `s14_queues`에서) | `docker compose up -d` |
| 14 | RabbitMQ 띄우기 (`api/lab` 폴더에서. ④ 방식과 실험에만 필요하다. 다 쓰면 `docker compose --profile broker stop rabbitmq`) | `docker compose --profile broker up -d rabbitmq` |
| 14 | 이 단계에서 더한 패키지 설치 (aiosmtpd, pika, tzdata) | `python -m pip install -r ../requirements.txt` |
| 14 | 서버용 DB(`library_s14`)를 만들고 표 구조를 최신으로 올리기(마이그레이션 0010) | `python setup_db.py` |
| 14 | 예제 데이터 넣기 (13단계와 같다) | `$env:BOOKS_SEED_PASSWORD="<이 실습에서만 쓰는 값>"; python setup_db.py --seed` |
| 14 | 가짜 메일 서버 띄우기 (터미널을 하나 더 열어 단계 폴더에서. 이 컴퓨터에서만 받는다. `--delay 0.5`로 느린 메일 서버) | `python fake_smtp_server.py --port 8279` |
| 14 | 서버 실행 (13단계 행의 환경 변수에 더해 `BOOKS_NOTIFY_MODE`(`queue` 기본, `inline`, `background`), `BOOKS_SMTP_HOST`·`BOOKS_SMTP_PORT`(기본 127.0.0.1:8279, 이 컴퓨터만), `BOOKS_JOB_MAX_ATTEMPTS`(기본 5), `BOOKS_JOB_LEASE`(기본 30초), `BOOKS_NOTIFY_TZ`(기본 `Asia/Seoul`), `BOOKS_NOTIFY_ENV`(기본 DB 이름), `BOOKS_JOB_REPUBLISH_AFTER`(기본 300초)를 읽는다) | `python -m uvicorn layered.main:app --port 8079 --http h11 --no-proxy-headers --no-access-log --log-config log_config.json` |
| 14 | 작업자 실행 (③ 작업 표에서 잡아 보낸다. Ctrl+C로 멈춘다) | `python worker.py pg` |
| 14 | ④ 중계와 소비자 실행 (터미널 두 개에서) | `python worker.py relay` / `python worker.py broker` |
| 14 | 반납 하루 전 알림 작업 넣기 (한 번 돌고 끝난다. `--every 60`이면 60초마다) | `python scheduler.py` |
| 14 | 반납 기한 안내 요청과 작업 상태 (`$a`는 회원 A로 로그인해 받은 접근 토큰. 202 응답의 `Location`이 작업 주소다) | `curl.exe -i -X POST http://127.0.0.1:8079/v2/rentals/1/reminders -H "Authorization: Bearer $a"` |
| 14 | 알림 시험 (PostgreSQL이나 RabbitMQ가 없으면 해당 시험을 건너뛰고 결과 끝에 `skipped`로 센다. 브로커 시험과 실험은 시험 환경의 알림 큐 세 개(`notify.library_s14_test.*`)를 비운다. 서버용 DB로 띄운 작업자의 큐(`notify.library_s14.*`)는 건드리지 않는다) | `python -W ignore -m unittest test_notifications test_notification_service test_notification_api test_smtp_mailer test_pg_queue test_broker -v` |
| 14 | 시험 모두 | `python -W ignore -m unittest` |
| 14 | 작업 큐 실험 (PostgreSQL과 RabbitMQ를 먼저 띄운다. 8079, 8279번 포트를 쓴다) | `python experiment.py --out results.txt` |
| 15 | 이 단계에서 더한 패키지 설치 (prometheus-client. 아래 행부터는 단계 폴더 `s15_deploy`에서) | `python -m pip install -r ../requirements.txt` |
| 15 | 시험 (빠른 묶음. PostgreSQL 시험까지 모두 하려면 api-lab을 띄우고 `all`) | `python run_tests.py fast` |
| 15 | 서버 이미지 만들기 (태그는 git 커밋. 실제로는 `pipeline.py`가 만든다) | `docker build -t books-api:dev --build-arg APP_VERSION=dev .` |
| 15 | 파이프라인 전체: 빠른 시험 → 비밀 값 찾기 → 빌드 → 마이그레이션 → 파랑-초록 배포 → 배포 뒤 확인 → 실패하면 되돌리기 (처음 한 번은 `--seed`로 예제 데이터를 넣는다. 비밀 값 파일이 없으면 `deploy/secrets/`에 만든다) | `python pipeline.py --seed` |
| 15 | 직전에 성공한 버전으로 되돌리기 | `python pipeline.py --rollback` |
| 15 | 프록시를 거쳐 부르기 (Caddy의 CA를 믿게 하고, localhost를 IPv4로만 찾게 한다) | `python -c "import httpx; t=httpx.HTTPTransport(verify='deploy/state/caddy-root.crt', local_address='0.0.0.0'); print(httpx.Client(transport=t).get('https://localhost:8443/v1/books?page_size=2').text)"` |
| 15 | 서버 한 대의 상태 확인과 지표 | `curl.exe -s http://127.0.0.1:8481/health/ready` / `curl.exe -s http://127.0.0.1:8481/metrics` |
| 15 | 백업과 다른 DB로 복원 (`deploy/state/backups/`에 남는다) | `python -m deploy.backup dump` / `python -m deploy.backup restore <백업 파일>` |
| 15 | 묶음 상태와 로그 (`deploy` 폴더에서) | `docker compose -p books-prod ps` / `docker compose -p books-prod logs blue1 --tail 20` |
| 15 | 묶음 내리기 (`deploy` 폴더에서. `-v`를 붙이면 DB 데이터도 지운다) | `docker compose -p books-prod --profile blue --profile green --profile worker down` |
| 16 | 이 단계는 패키지를 더하지 않았다. 아래 행부터는 단계 폴더 `s16_load`에서. 부하 도구는 Docker 이미지(`grafana/k6:1.4.2`)라 따로 설치하지 않는다 | |
| 16 | 시험 (빠른 묶음. PostgreSQL 시험까지 모두 하려면 api-lab을 띄우고 `all`) | `python run_tests.py fast` |
| 16 | 부하 시험과 장애 실험 모두 (books-load 묶음을 지우고 새로 만든다. 약 150분. 8444–8448, 5480번 포트를 쓴다. 결과는 `results.txt`) | `python experiment.py --reset` |
| 16 | 실험 하나만 다시 (이름: steady, ramp, pool, ratelimit, wide, diag, fix, fixsteady, workers, loginsplit, recount, spike, soak, db, payment, mail, mailretry. `results.txt`의 그 절만 바뀐다. 묶음이 떠 있지 않으면 `--reset`을 붙인다) | `python experiment.py ramp` |
| 16 | 부하 시험 묶음 상태와 로그 (`load` 폴더에서) | `docker compose -p books-load ps` / `docker compose -p books-load logs app1 --tail 20` |
| 16 | Toxiproxy 통로와 걸린 독 보기 | `curl.exe -s http://127.0.0.1:5480/proxies` |
| 16 | 결제 기능 끄기와 다시 켜기 (서버를 다시 켜지 않는다. 바꾼 뒤 1초가 지나서 들어온 요청부터 반영) | `Set-Content load/flags/flags.json '{"payments": false}'` / `Set-Content load/flags/flags.json '{}'` |
| 16 | 묶음 내리기 (DB 볼륨까지 지운다) | `python experiment.py --down` |
| 18 | 이 단계에서 더한 패키지 설치 (redis. 아래 행부터는 단계 폴더 `s18_cache`에서) | `python -m pip install -r ../requirements.txt` |
| 18 | api-lab Redis 띄우기와 내리기 (Redis 시험과 이 컴퓨터 실험에 필요) | `docker compose -p api-lab -f ../docker-compose.yml --profile cache up -d redis` / `docker compose -p api-lab -f ../docker-compose.yml --profile cache stop redis` |
| 18 | 시험 (빠른 묶음. PostgreSQL·Redis 시험까지 모두 하려면 api-lab PostgreSQL과 Redis를 띄우고 `all`. Redis가 없으면 Redis 시험만 건너뛴다) | `python run_tests.py fast` |
| 18 | 서버 실행 (캐시 설정은 `layered/main.py` 머리말. 예: Redis 캐시) | `$env:BOOKS_BOOK_CACHE="redis"; python -m uvicorn layered.main:app --port 8081 --http h11 --no-proxy-headers` |
| 18 | 이 컴퓨터 실험 (api-lab의 PostgreSQL과 Redis를 쓴다. 약 7분. 결과는 `results.txt`) | `python experiment.py hitmodel race staleness stampede keysize` |
| 18 | 부하 묶음 실험 (books-cache 묶음을 지우고 새로 만든다. 실험만 61분 12초, 묶음 만들기 제외. 8454–8458, 5481번 포트를 쓴다. 실행마다 묶음 전용 Redis의 키를 모두 지운다(FLUSHALL). 다른 Redis를 가리키게 바꾸지 않는다) | `python experiment.py --reset idle readlock capacity capacity_fine capacity_warm workers modes redis_fault` |
| 18 | Toxiproxy 통로와 걸린 독 보기 | `curl.exe -s http://127.0.0.1:5481/proxies` |
| 18 | 부하 묶음 내리기 (DB 볼륨까지 지운다) | `python experiment.py --down` |
| 19 | 시험 (단계 폴더 `s19_scale`에서. 빠른 묶음. 복제본 나누기 시험은 api-lab PostgreSQL 안에서 멈춘 복제본을 흉내 내므로 `all`에서 돈다) | `python run_tests.py fast` |
| 19 | 서버 실행 (복제본 설정은 `layered/main.py` 머리말. 복제본 없이 띄우면 18단계와 같다) | `python -m uvicorn layered.main:app --port 8082 --http h11 --no-proxy-headers` |
| 19 | 부하 묶음 실험 (books-scale 묶음을 지우고 새로 만든다. 주 DB와 복제본 두 대, 노드마다 CPU 0.15코어. 실험만 약 66분, 그중 처리 한계 비교가 47분 36초. 5490–5496번 포트를 쓴다. 결과는 `results.txt`) | `python experiment.py --reset replication preflight capacity ryw lag_fallback replica_fault` |
| 19 | 실험 하나만 다시 (이름: replication, preflight, capacity, ryw, lag_fallback, replica_fault. 묶음이 떠 있어야 한다. `results.txt`의 그 절만 바뀐다) | `python experiment.py ryw` |
| 19 | 샤딩 흉내 (api-lab PostgreSQL에 시험용 DB 두 개 `library_s19_shard0_test`, `library_s19_shard1_test`가 없으면 만들고, 그 안의 실험 표를 지우고 다시 만든다. 약 5초. 결과 머리말을 쓰려고 `docker version`도 부르므로 Docker가 켜져 있어야 한다) | `python experiment.py sharding` |
| 19 | 복제본의 적용 위치와 지연 보기 (`load` 폴더에서) | `docker compose -p books-scale exec db psql -U books -d library -c "SELECT application_name, state, sync_state, replay_lsn FROM pg_stat_replication"` |
| 19 | 부하 묶음 내리기 (DB와 복제본 볼륨까지 지운다) | `python experiment.py --down` |
| 20 | 시험 (단계 폴더 `s20_services`에서. 나눈 서비스의 시험만. 저장소 시험은 api-lab PostgreSQL을 쓴다) | `python -m unittest test_split_kernel test_split_services test_split_http test_split_contract test_split_pg` |
| 20 | 나눈 서비스 묶음 실험 (books-split 묶음을 지우고 새로 만든다. 실험만 16분 29초(이미지 만들기 제외). 5500–5506번 포트를 쓴다. 결과는 `results.txt`) | `python experiment.py --reset check hop cascade storm jitter_sim deadline async` |
| 20 | 실험 하나만 다시 (이름: check, hop, cascade, storm, jitter_sim, deadline, async. `results.txt`의 그 절만 바뀐다. 묶음이 없으면 띄운다) | `python experiment.py deadline` |
| 20 | 결제 서비스 로그에서 요청 번호 찾기 (`split` 폴더에서) | `docker compose -p books-split logs payment --tail 20` |
| 20 | 나눈 서비스 묶음 내리기 (DB 볼륨까지 지운다) | `python experiment.py --down` |
| 21 | 시험 (단계 폴더 `s21_consistency`에서. 이 단계 시험과 나눈 서비스 시험. 저장소 시험은 api-lab PostgreSQL을 쓴다) | `python -m unittest test_consist_domain test_consist_flow test_consist_http test_consist_pg test_split_kernel test_split_services test_split_http test_split_contract test_split_pg` |
| 21 | 일관성 실험 (books-consist 묶음을 지우고 새로 만든다. 실험만 9분 46초(이미지 만들기와 묶음 띄우기를 넣으면 10분 12초). 5510–5518번 포트를 쓴다. 결과는 `results.txt`) | `python experiment.py --reset check dedupe saga cancel reconcile outbox visible tpc choreo_sim` |
| 21 | 실험 하나만 다시 (이름: check, dedupe, saga, cancel, reconcile, outbox, visible, tpc, choreo_sim. `results.txt`의 그 절만 바뀐다. cancel과 reconcile은 saga 뒤에 같은 DB에서 이어 하므로 셋을 함께 돌린다) | `python experiment.py saga cancel reconcile` |
| 22 | 시험 (단계 폴더 `s22_events`에서. 이 단계 시험만. PostgreSQL, RabbitMQ가 있어야 PG·브로커 시험이 돈다) | `python -m unittest test_events_domain test_events_contract test_events_http test_events_pg test_events_broker` |
| 22 | 이 컴퓨터 실험 (api-lab의 PostgreSQL, RabbitMQ, Redis를 쓴다. 다섯 실험 15분 51초. 결과는 `results.txt`) | `python experiment.py order poison cache payload replay` |
| 22 | 묶음 실험 (books-events 묶음을 지우고 새로 만든다. 이미지 만들기 포함 1분 57초. 5520–5528번 포트를 쓴다) | `python experiment.py --reset check mixed` |
| 22 | 실패 큐의 메시지를 원래 큐로 되돌리기 (`split` 폴더에서. 원인을 고친 뒤) | `docker compose -p books-events exec readmodel python -m split.readmodel.worker requeue-dead` |
| 22 | 묶음 내리기 (DB 볼륨까지 지운다) | `python experiment.py --down` |
| 23 | 시험 (단계 폴더 `s23_changes`에서. 이 단계 시험만. PostgreSQL이 있어야 PG 시험이 돈다) | `python -m unittest test_changes_domain test_changes_pg` |
| 23 | 묶음 실험 (books-changes 묶음을 지우고 새로 만든다. 5530–5533번 포트를 쓴다. 결과는 `results.txt`) | `python experiment.py --reset bigbang expand locks canary` |
| 23 | 기능 플래그 실험 (묶음 없이 돈다) | `python experiment.py flags` |
| 23 | 카나리 비율 손으로 바꾸기 (묶음이 떠 있을 때. 초록에 5%) | `curl.exe -X PUT http://127.0.0.1:5530/_router/weights -H "Content-Type: application/json" -d '{\"blue\":95,\"green\":5}'` |
| 23 | 묶음 내리기 (DB 볼륨과 이미지까지 지운다) | `python experiment.py --down` |
| 24 | 시험 (단계 폴더 `s24_observe`에서. 이 단계 시험만. PostgreSQL과 RabbitMQ가 있어야 통합 시험이 돈다. 경보 규칙 시험은 묶음과 같은 판의 `prom/prometheus` 이미지가 있어야 돈다) | `python -m unittest test_observe_domain test_observe_infra test_observe_pg test_observe_rules` |
| 24 | 묶음 실험 (books-observe 묶음을 지우고 새로 만든다. 5540–5551번 포트를 쓴다. 결과는 `results.txt`) | `python experiment.py --reset check culprit sampling overhead where silent` |
| 24 | 소진 속도 경보 실험 (약 40분. 묶음이 떠 있으면 그대로 쓴다) | `python experiment.py slo` |
| 24 | 라벨 폭발 실험 (묶음 없이 돈다) | `python experiment.py cardinality` |
| 24 | 구간 만들기 비용 실험 (묶음 없이 돈다. 몇 분) | `python experiment.py spancost` |
| 24 | 추적과 지표 화면 보기 (묶음이 떠 있을 때) | Jaeger `http://127.0.0.1:5549`, Prometheus `http://127.0.0.1:5550` |
| 24 | 묶음 내리기 (DB 볼륨까지 지운다) | `python experiment.py --down` |
| 21 | 사람이 볼 사가 목록 보기 (관리 토큰이 필요하다. 실험 스크립트의 `admin("rental")`이 만든다) | `python -c "import experiment as e, httpx; print(httpx.get(e.RENTAL_DIRECT + '/internal/admin/attention', headers=e.admin('rental')).json())"` |
| 21 | 일관성 묶음 내리기 (DB 볼륨까지 지운다) | `python experiment.py --down` |
| 15 | 배포 실험 (books-prod 묶음의 DB 볼륨과 `deploy/state`(백업 포함)를 지우고 새로 만든다. 약 6–8분. 8443, 8481–8484번 포트를 쓴다) | `python experiment.py --reset` |

Windows 터미널에서 한글이 깨지면 먼저 `$env:PYTHONIOENCODING="utf-8"`을 실행한다.

- 1–3단계 실험 스크립트는 서버를 직접 띄우고 끈다. 4단계 실험은 서버 없이 앱을 직접 불러서 잰다. 실험 전에 직접 띄운 서버(1단계 8001, 8002번, 2단계 8011, 8012번, 3단계 8021, 8022, 8023번 포트)는 꺼 둔다. 포트가 이미 쓰이고 있으면 스크립트는 실험하지 않고 멈춘다.
- 3단계 서버는 환경 변수 `BOOKS_DB`(파일 DB 경로)와 `BOOKS_DEBUG`(`1`이면 개발용 오류 화면)를 읽는다. 셸에서 설정하면 그 셸에서 띄우는 서버와 시험에 모두 이어지므로, 다 쓴 뒤에는 `Remove-Item Env:BOOKS_DB`처럼 지운다. 서버는 시작할 때 DB 표를 지우고 다시 만들므로 지켜야 할 파일을 가리키지 않는다.
- 서버에 직접 요청을 보낼 때 PowerShell에서는 `curl` 대신 `curl.exe`를 쓴다. PowerShell 5.1의 `curl`은 다른 명령(`Invoke-WebRequest`)의 별칭이다. 예: `curl.exe -i http://127.0.0.1:8022/books/abc`
- 4단계의 세 서버도 `BOOKS_DB`를 읽고, 시작할 때 표를 지우고 예제 데이터를 다시 넣는다. 지켜야 할 파일을 가리키지 않는다. 설정하지 않으면 실행할 때마다 메모리 DB를 새로 만들고, 서버를 끄면 데이터가 사라진다.
- 4단계 실험은 규칙 변경 패치를 적용하려고 `git` 명령(`git apply`)을 쓴다. `git`이 설치되어 있어야 하고, 패치는 시스템 임시 폴더에 코드를 복사해서 적용하므로 저장소의 파일은 바뀌지 않는다.
- 5단계 서버는 환경 변수 `BOOKS_STORE`(`pg` 기본, `sqlite`, `memory`), `BOOKS_LOCK_MODE`(`for_update` 기본, `none`, `serializable`), `BOOKS_DATABASE_URL`, `BOOKS_POOL_SIZE`(연결 묶음의 최대 연결 수, 기본 10), `BOOKS_POOL_TIMEOUT`(연결을 기다리는 최대 초, 기본 30. 넘으면 503)을 읽는다. 회원별 대여 목록(`GET /members/{id}/rentals`)은 `pg`에서만 되고, 다른 저장소에서는 501로 답한다. 서버는 시작할 때 데이터를 건드리지 않는다. 예제 데이터는 `python seed.py`로 넣고, 실행 중인 서버에서는 `POST /_debug/reset`이 같은 일을 한다. 시험과 실험은 서버용 DB(`library`)가 아니라 시험 전용 DB(`library_test`)에서 표를 비우고 표 구조를 오르내린다. 그래서 시험을 돌려도 서버의 데이터는 그대로다. 서버를 처음 쓸 때만 `python -m alembic upgrade head`와 `python seed.py`를 실행한다.
- 6단계는 5단계와 표 구조가 달라(마이그레이션 0003) 같은 PostgreSQL 컨테이너 안에서 DB를 따로 쓴다. 서버용은 `library_s06`, 시험과 실험용은 `library_s06_test`다. 시험 전용 DB는 시험이 처음 돌 때 저절로 만들어진다. 서버는 환경 변수 `BOOKS_AUTH_MODE`(`session` 기본, `jwt`, `jwt_denylist`), `BOOKS_HIDE_FOREIGN`(`1` 기본이면 남의 대여 기록에 404, `0`이면 403), `BOOKS_SEED_PASSWORD`(예제 회원 세 명의 비밀번호), `BOOKS_DEBUG_ROUTES`(`1`이면 실습용 주소를 연다. 없으면 404), `BOOKS_JWT_SECRET`과 `BOOKS_CSRF_SECRET`(없으면 서버를 켤 때마다 무작위로 만든다)을 읽는다. 전체 목록은 `layered/main.py` 머리말에 있다. 로그인 명령의 JSON 따옴표 이스케이프(`\"`)는 PowerShell 5.1에서 `curl.exe`에 넘길 때 필요하다.
- `docker compose up -d` 직후에는 PostgreSQL이 접속을 받을 준비가 덜 됐을 수 있다. `setup_db.py`나 시험이 접속 오류를 내면 몇 초 뒤 다시 실행한다. 준비됐는지는 `docker compose -p api-lab -f api/lab/docker-compose.yml exec postgres pg_isready -U api`로 확인한다.
- 시험 전용 DB 보호 장치의 한계: 기본 주소를 쓰면 서버용과 시험용 DB 이름이 달라 안전하다. 주소를 직접 정하는 경우, 보호 장치는 주소의 호스트·포트·DB 이름과, 접속한 DB의 이름과 서버 쪽 포트만 비교한다. 그래서 서로 다른 PostgreSQL 서버를 같은 DB로 잘못 보고 멈출 수 있고(안전한 쪽), 서버용 DB에 접속할 수 없으면 두 번째 비교를 건너뛴다. 시험과 실험에는 시험 전용 DB만 쓴다.
- 7단계 실험은 시험 전용 DB에 책 100만 권을 넣고 인덱스를 지웠다가 다시 만든다. 오류나 Ctrl+C로 멈춰도 끝에서 표를 비우고 인덱스를 다시 만들지만, 프로세스가 강제로 끝나면(작업 관리자에서 종료 등) 데이터나 지운 인덱스 상태가 남을 수 있다. 그때는 실험을 다시 실행한다(끝까지 돌면 표를 비우고 인덱스를 다시 만든다).
- 7단계는 6단계와 표 구조가 달라(마이그레이션 0004, 책의 등록 시각과 정렬용 인덱스) DB를 따로 쓴다. 서버용은 `library_s07`, 시험과 실험용은 `library_s07_test`다. `GET /books`의 응답이 배열에서 객체(`{"items": [...]}`)로 바뀌었다. 커서 서명 키 `BOOKS_CURSOR_SECRET`(32바이트 이상)을 정하지 않으면 서버를 켤 때마다 새로 만들어서, 다시 켠 뒤에는 예전 커서가 422가 된다.
- 8단계는 7단계와 표 구조가 달라(마이그레이션 0005, 회원의 `api_version` 열) DB를 따로 쓴다. 서버용은 `library_s08`, 시험용은 `library_s08_test`다. 버전 방식은 `BOOKS_VERSIONING`으로 고른다. path 방식(기본)에서 버전 없는 `/books`는 6단계와 같은 배열(모양 1)을 주고, 7단계의 객체 응답은 `/v2/books`로 옮겼다. 환경 변수 전체 목록은 `layered/main.py` 머리말에 있다.
- 9단계는 8단계와 표 구조가 달라(마이그레이션 0006, 책의 `version`과 `updated_at` 열, `rate_counters` 표) DB를 따로 쓴다. 서버용은 `library_s09`, 시험과 실험용은 `library_s09_test`다. 서버는 요청 수 제한을 기본으로 켠다(`BOOKS_RATE_LIMIT=token_bucket:120/60`, 로그인은 이메일마다 `BOOKS_LOGIN_LIMIT=fixed:10/300`). 끄려면 `off`로 정한다. 캐시와 요청 수 제한 환경 변수는 틀린 값(빈 문자열 포함)이면 서버를 켤 때 멈춘다. 전체 목록은 `layered/main.py` 머리말에 있다.
- 10단계는 9단계와 표 구조가 달라(마이그레이션 0007의 `payments`와 `idempotency_keys` 표, 0008의 "대여 기록 하나에 결제 하나" 부분 고유 인덱스, 0009의 시도 번호·대조 시각·다시 보내도 되는 시각 열과 review 상태, 결제를 지우지 않는 외래 키) DB를 따로 쓴다. 서버용은 `library_s10`, 시험과 실험용은 `library_s10_test`다. 결제 주소(`POST /v2/payments`)는 `Idempotency-Key` 헤더가 꼭 있어야 한다. 서버는 결제 서비스 주소(`BOOKS_PAYMENT_URL`, 기본 `http://127.0.0.1:8175`)로 결제를 보내므로, 가짜 결제 서비스를 먼저 띄운다. 띄우지 않으면 결제가 503(결제 서비스에 보내지 못함)으로 끝난다. 결제 설정 환경 변수 전체 목록은 `layered/main.py` 머리말에 있다.
  - 결제 서비스 주소는 내 컴퓨터(루프백, `127.0.0.1`)의 가짜 결제 서비스다. 실제 결제 서비스 주소를 넣지 않는다. 서버는 주소의 형식(http나 https, ASCII 호스트, 1–65535 포트, 쿼리와 조각 없음)만 검사하고 어디인지는 막지 않는다. `HTTP_PROXY`나 `ALL_PROXY` 환경 변수가 있으면 httpx가 프록시로 보낼 수 있으니 `$env:NO_PROXY="127.0.0.1"`을 함께 둔다.
  - 위 표의 `-d '{\"book_id\":1}'`처럼 따옴표 앞에 `\`를 붙인 것은 Windows PowerShell 5.1 기준이다. PowerShell 7.3 이상은 외부 프로그램에 따옴표를 그대로 넘기므로 `-d '{"book_id":1}'`처럼 `\` 없이 쓴다.
- 11단계는 10단계를 이어받지 않고, 같은 도메인과 응용 계층 위에 표현 계층 세 개(REST, GraphQL, gRPC)만 두고 비교하는 작은 예제다. 표 구조는 `schema.sql` 하나이고(마이그레이션 도구 없음), 서버용은 `library_s11`, 시험과 실험용은 `library_s11_test`다. 서버는 두 개다. REST와 GraphQL은 uvicorn 하나(8076번), gRPC는 따로(50076번) 뜬다. 날짜는 예제 시계로 2026-12-01에 고정했다(연체일이 실행 날짜에 따라 바뀌지 않게). 로그인 주소가 없어 토큰은 `make_token.py`로 만든다. 저장소를 메모리로 바꾸려면 `$env:BOOKS_STORE="memory"`(PostgreSQL 없이 서버 실습). 환경 변수 전체 목록은 `library/config.py` 머리말에 있다.
  - gRPC 연결은 TLS 없이(내 컴퓨터 안 실습용) 연다. `HTTP_PROXY` 환경 변수가 있으면 grpcio가 프록시로 보내려 할 수 있으니 `$env:NO_PROXY="127.0.0.1"`을 함께 둔다.
- 12단계는 10단계 서비스를 복사해 시험 정리와 로그를 더했다. 표 구조는 10단계와 같고, 서버용은 `library_s12`, 시험과 실험용은 `library_s12_test`다. 시험 DB 보호 장치(`pg_support.py`)는 11단계 2회차 검토에서 고친 것을 가져왔다. 로그는 서버를 띄울 때 `--log-config log_config.json`으로 설정한다. 앱 코드는 로그 설정을 하지 않으므로, 이 옵션을 빼면 시험처럼 로그가 남지 않는다(처리하지 못한 예외만 파이썬 기본 동작으로 문장 한 줄이 표준 오류에 나온다). 시험 묶음과 종류는 `run_tests.py` 머리말에 있다.
- 13단계는 12단계 서비스를 복사해 권한 표(`layered/access.py`), HTTP 보안 설정(`layered/http_security.py`), 대여 영수증 주소를 더했다. 표 구조는 12단계와 같고, 서버용은 `library_s13`, 시험용은 `library_s13_test`다. 새 주소를 만들면 `layered/access.py`의 권한 표에 한 줄을 더해야 한다. 빠뜨리면 앱을 만들 때 `AccessTableError`로 멈춘다.
  - 13단계부터 실습용 주소(`/_debug/reset`, `/_debug/stats`, `/_debug/reconcile`)는 `BOOKS_DEBUG_ROUTES=1`로 열어도 관리자 토큰(`Authorization: Bearer`)이 있어야 쓴다. 12단계까지의 실습 순서(로그인 없이 `/_debug/reset`으로 예제 데이터 넣기)는 13단계에서는 `python setup_db.py --seed`로 바꾼다.
- 14단계는 13단계 서비스를 복사해 알림 작업(`layered/notifications.py`, `layered/notification_service.py`), 작업 표(마이그레이션 0010), 메일 보내기(`layered/smtp_mailer.py`), RabbitMQ 연결(`layered/rabbit_bus.py`), 작업자(`worker.py`), 스케줄러(`scheduler.py`), 가짜 메일 서버(`fake_smtp_server.py`)를 더했다. 서버용은 `library_s14`, 시험과 실험용은 `library_s14_test`다. 메일은 이 컴퓨터의 가짜 메일 서버로만 보낸다(`BOOKS_SMTP_HOST`가 이 컴퓨터가 아니면 서버와 작업자가 뜨지 않는다). 서버는 메일을 보내지 않고 작업 표에 넣기만 하므로(기본 `BOOKS_NOTIFY_MODE=queue`), 메일이 나가려면 `worker.py pg`를 함께 띄운다.
- 15단계는 14단계 서비스를 복사해 상태 확인 주소와 지표(`layered/health.py`), 비밀 값 파일 읽기(`layered/env_secrets.py`), 컨테이너 이미지(`Dockerfile`, `.dockerignore`), 배포 도구(`deploy/`, `pipeline.py`)를 더했다. 컨테이너 없이 띄우는 서버용 DB는 `library_s15`, 시험용은 `library_s15_test`다. 운영 비슷한 묶음은 `deploy/compose.yml`로 자기 PostgreSQL을 따로 띄우고, `pipeline.py`가 띄우고 바꾼다. GitHub Actions 예시(`ci/github-actions.yml`)와 Fly.io 설정(`deploy/cloud/fly.toml`)은 만들기만 하고 실행하지 않았다.
- 16단계는 15단계 서비스를 복사해 넘치는 요청 덜어 내기(`layered/load_shed.py`), 기능 끄기 스위치(`layered/flags.py`), DB 문장 시간 제한, DB 오류의 503(처리 여부와 요청 종류별 다시 보내는 법), 비밀번호 해시 동시 계산 묶기, 연결 묶음 지표를 더했다. 부하 시험 묶음의 서버 한 대는 uvicorn 작업 프로세스 하나가 기본이고 `APP_WORKERS`로 늘릴 수 있다. 표 구조는 15단계와 같고, 서버용 DB는 `library_s16`, 시험용은 `library_s16_test`다. 부하 시험 묶음(`load/`)은 Caddy, 서버 두 대(또는 네 대), Toxiproxy, 자기 PostgreSQL, 가짜 결제 서비스와 메일 서버를 띄우고, k6(Docker 이미지)로 부하를 보낸다. 서버, 작업자, 가짜 서비스가 Toxiproxy 컨테이너의 네트워크 공간을 함께 써서, 서버 쪽 주소 검사(결제·메일은 이 컴퓨터만)를 풀지 않고도 모든 연결이 Toxiproxy를 거친다. 부하는 모두 이 컴퓨터의 Docker 네트워크 안에서만 보낸다.
- 18단계는 16단계 서비스를 복사해 책 한 권 읽기의 캐시를 더했다. 캐시 규칙(`layered/cache_policy.py`)은 도메인, 캐시 흐름(`layered/book_cache.py`, cache-aside)은 응용, 저장소 세 가지(메모리 `cache_memory.py`, Redis `cache_redis.py`, 2단 `cache_tiered.py`)는 인프라이고, 도메인과 응용은 Redis를 모른다(약속 `ports.CacheStore`). 캐시는 기본으로 꺼져 있다(`BOOKS_BOOK_CACHE=off`). 켜면 책을 고치거나 지울 때 커밋한 뒤에 캐시를 지우고, 판 번호로 옛 값이 다시 들어가는 것을 막는다. Redis가 느리거나 죽으면 시간 제한(50ms)과 회로 차단기 뒤에 DB로 읽는다. 표 구조는 16단계와 같고, 서버용 DB는 `library_s18`, 시험용은 `library_s18_test`다. api-lab의 Redis는 `cache` 묶음으로 필요할 때만 띄운다(127.0.0.1:6390). 부하 묶음(`load/`, 프로젝트 이름 `books-cache`)은 16단계 묶음에 Redis를 더했고, 서버의 Redis 연결도 Toxiproxy를 거친다.
- 19단계는 18단계 서비스를 복사해 읽기 복제본을 더했다. 읽기 종류마다 주 DB와 복제본 중 어디서 읽을지 정하는 규칙(`layered/read_routing.py`)은 도메인, 복제본 연결 묶음과 상태 확인(`layered/replicas.py`)과 저장소의 `read()`(`layered/pg_repo.py`)는 인프라다. 응용(`services.py`)은 읽기마다 종류만 붙인다. 복제본은 기본으로 쓰지 않는다(`BOOKS_READ_REPLICAS=0`). 자기 쓰기 읽기 보장은 `BOOKS_READ_YOUR_WRITES`로 sticky(쿠키 `books_recent_write`) 또는 lsn(응답 헤더 `Books-Write-LSN`, 요청 헤더 `Books-Read-After`)을 고른다. 표 구조는 18단계와 같고, 서버용 DB는 `library_s19`, 시험용은 `library_s19_test`다. 부하 묶음(`load/`, 프로젝트 이름 `books-scale`)은 18단계 묶음에 복제본 두 대를 더했고, 복제 계정 비밀번호는 `load/secrets/`의 파일에서 읽는다. 샤딩 규칙(`layered/sharding.py`)은 서버에 붙이지 않고 `shard_demo.py`에서만 쓴다.
- 20단계는 19단계 폴더를 복사했지만, 하나로 된 서버(`layered/`), 부하 묶음(`load/`), `shard_demo.py`는 19단계 그대로 두고 쓰지 않는다. 나눈 서비스는 새 폴더 `split/`에 있다. 서비스 셋(대여 `split/rental/`, 결제 `split/payment/`, 알림 `split/notify/`)이 각자 도메인(`domain.py`, `ports.py`), 응용(`service.py`), 표현(`app.py`), 인프라(`repo_pg.py`, `payments_http.py` 등)를 갖고, 서비스 사이의 공통 부품(남은 시간, 재시도와 예산, 회로 차단기, 동시 호출 상한, 내부 토큰, 요청 번호)은 도메인 부품 `split/kernel/`에 있다. 대여 서비스 코드는 결제 서비스 코드를 불러오지 않는다(실험 1의 비교용 `payments_local.py`만 결제의 응용 계층 공개 함수를 부른다). 묶음(`split/compose.yml`, 프로젝트 이름 `books-split`)은 게이트웨이(Caddy), 대여·결제·알림 서비스, 가짜 결제 대행사, Toxiproxy, RabbitMQ, PostgreSQL 한 대(DB 셋, 계정 셋)를 띄운다. 비밀 값은 `split/secrets/`에 실행 때 만든다.
- 21단계는 20단계 폴더를 복사해 나눈 서비스(`split/`)를 키웠다. 포인트 서비스(`split/points/`: 도메인 `domain.py`, 응용 `service.py`, 표현 `app.py`, 인프라 `repo_pg.py`, `repo_memory.py`)를 새로 두었다. 대여 서비스에는 사가 규칙(`split/rental/saga.py`, 도메인), 조정자(`saga_runner.py`, 응용), 대사(`reconcile.py`, 응용), 포인트 서비스 클라이언트(`points_http.py`, 인프라)를 더했고, 결제 서비스에는 키 닫기, 환불, 대사를 더했다. 장애 주입(`split/kernel/faults.py`)은 환경 변수 `BOOKS_CRASH`로 정한 지점에서 프로세스를 바로 끝낸다. 대여 만들기는 `Idempotency-Key`(선택)와 부분 고유 인덱스로 두 번 만들지 않는다. 대여료가 있는 대여는 202와 상태 필드(`pending_payment` → `confirmed`/`cancelled`)로 답한다. 묶음(`split/compose.yml`, 프로젝트 이름 `books-consist`)은 20단계 묶음에 포인트 서비스를 더했고, PostgreSQL 한 대 안에 DB 넷, 계정 넷을 둔다. 하나로 된 서버(`layered/`)와 부하 묶음(`load/`)은 쓰지 않는다.
- 22단계는 21단계 폴더를 복사해 나눈 서비스(`split/`)를 키웠다. 이벤트 봉투(`split/events/envelope.py`, 도메인)와 읽기 모델 서비스(`split/readmodel/`: 도메인 `domain.py`, 인프라 `repo_pg.py`, 응용과 인프라 `worker.py`)를 새로 두었다. 대여 서비스는 대여마다 판 번호를 올려 이벤트에 순번과 상태를 싣고, outbox를 이벤트 목록으로 내준다(`GET /internal/admin/events`, 관리 토큰). 18단계 캐시 무효화를 아웃박스로 옮기느라 하나로 된 서버(`layered/`)의 `services.py`, `pg_repo.py`, `memory_repo.py`, `ports.py`도 고치고 `cache_outbox.py`와 마이그레이션 0011을 더했다. 묶음(`split/compose.yml`, 프로젝트 이름 `books-events`)은 21단계 묶음에 읽기 모델 서비스와 그 DB를 더했다.
- 23단계는 22단계 폴더를 복사해 표 구조 바꾸기를 재는 작은 회원 서비스(`changes/`)를 새로 두었다. 표 구조 단계와 앱 판이 같이 돌아도 되는지 판단(`changes/plan.py`)과 카나리 상태 기계(`changes/canary.py`)는 도메인, 표 구조 바꾸기와 `lock_timeout` 다시 하기, 나눠 채우기(`changes/schema.py`)는 인프라, 회원 서비스(`changes/app.py`, 판은 `APP_VERSION` v1–v4)와 프록시(`changes/router.py`)는 표현이다. 16단계 기능 스위치 파일에 회원별 규칙(비율, 지정 회원, 끄기 목록)을 더했다(도메인 `layered/rollout.py`, 인프라 `layered/flags.py`의 `enabled_for`). 나눈 서비스(`split/`)와 하나로 된 서버의 다른 부분은 22단계 그대로이고 실험에 쓰지 않는다. 복사해 온 `split/compose.yml`은 프로젝트 이름(`books-events`)과 포트(5520–5528)가 22단계와 같으므로 22단계 묶음과 함께 띄우지 않는다. 묶음(`changes/compose.yml`, 프로젝트 이름 `books-changes`)의 비밀 값은 `changes/secrets/`에 실행 때 만든다.
- 24단계는 23단계 폴더를 복사해 나눈 서비스(`split/`)에 관측을 붙였다. 서비스 수준 목표와 소진 속도 계산(`split/observe/slo.py`)과 브로커에 다시 붙을 때 기다리는 시간과 연속 실패 횟수 상한(`split/kernel/reconnect.py`)은 도메인, 추적 설정과 메시지 머리글로 추적 잇기(`split/observe/tracing.py`), 지표 정의(`split/observe/metrics.py`), outbox의 추적 문맥 칸(`split/rental/repo_pg.py`), 중계의 막힘 시간 제한(`split/rental/outbox_relay.py`)은 인프라, 요청 지표 미들웨어와 `/metrics`(`metrics.install`)는 표현이다. 도메인 코드(`rental/domain.py`, `saga.py` 등)는 추적과 지표를 모른다. 수집기, Prometheus 규칙은 `split/observe-config/`에 있다. 묶음(`split/compose.yml`, 프로젝트 이름 `books-observe`)의 비밀 값은 `split/secrets/`에 실행 때 만든다. 23단계의 회원 서비스(`changes/`)는 복사만 했고 쓰지 않는다.
- 결과를 파일로 남길 때는 셸의 `>` 대신 `--out`을 쓴다. Windows PowerShell 5.1에서 `>`로 저장하면 파일이 UTF-16으로 저장될 수 있다.

### 예제 코드의 계층 구조

4단계부터 예제 코드를 계층으로 나눈다(`lab/s04_layers/layered/`). 5단계(`lab/s05_db_transactions/layered/`)는 같은 구조에 PostgreSQL 저장소와 파일 두 개를 더했다. 6단계(`lab/s06_auth/layered/`)는 인증 흐름(`auth_service.py`)과 비밀번호 해시(`passwords.py`), JWT(`jwt_codec.py`)를 더하고, 5단계의 동시성 비교용 파일(`retrying.py`, `reports.py`, `sqlite_repo.py`)은 가져오지 않았다. 7단계(`lab/s07_pagination/layered/`)는 6단계를 복사해 목록 나누기를 더했다. 커서 문자열 서명(`cursor_codec.py`, 인프라)을 새로 두고, 필터와 정렬과 커서 내용 검사는 도메인(`domain.py`)에 두었다. 8단계(`lab/s08_versioning/layered/`)는 7단계를 복사해 버전 관리를 더했다. 버전 해석과 폐지 예고(`versions.py`), 응답 모양 선언(`schemas.py`)은 모두 표현 계층이고, 규칙과 저장소는 버전과 관계없이 하나다. 9단계(`lab/s09_cache_ratelimit/layered/`)는 8단계를 복사해 HTTP 캐시와 요청 수 제한을 더했다. ETag 읽기와 조건 확인(`http_cache.py`), 429 응답과 클라이언트 IP 정하기(`limits_http.py`), 설정 묶음(`http_policy.py`)은 표현 계층이다. 제한 방식 네 가지의 계산(`ratelimit.py`)은 도메인이고, 카운터 저장소(`counter_store.py`)는 인프라다. `main.py`는 조립 지점이라 저장소 구현(인프라)을 불러와 끼운다. 다른 표현 계층 파일은 인프라를 불러오지 않는다. 10단계(`lab/s10_resilience/layered/`)는 9단계를 복사해 연체료 결제를 더했다. 결제 흐름(멱등 키 확인, 재시도, 전체 마감, 대조 작업)은 응용 계층(`payment_service.py`)이다. 결제 상태 기계와 멱등 키 규칙(`payments.py`), 재시도 간격과 회로 차단기 계산(`resilience.py`)은 도메인이다. 결제 서비스 호출(`payment_gateway.py`, httpx)과 시험용 가짜(`memory_gateway.py`)는 인프라로, 도메인의 약속(`ports.PaymentGateway`)을 구현한다. 한 번의 HTTP 요청에 거는 시간 제한은 인프라가, 몇 번 다시 보낼지와 전체 마감은 응용 계층이 정한다. 11단계(`lab/s11_api_styles/library/`)는 앞 단계를 복사하지 않고 비교용으로 작게 새로 만들었다. 도메인(`domain.py`, `ports.py`)과 응용(`services.py`) 하나 위에 표현 계층 세 개(`rest_api.py`, `graphql_api.py`, `grpc_api.py`)를 두고, 세 표현 계층은 서로를 불러오지 않는다(`test_layers.py`가 확인). 조립 지점은 `config.py`(환경 변수 읽기와 검사), `composition.py`(설정으로 저장소와 토큰 도구를 고름), `main.py`(HTTP 서버), `grpc_main.py`(gRPC 서버)다. 무엇을 고치려면 어느 파일을 보는지는 아래와 같다.

| 계층 | 파일 | 하는 일 | 이런 변경이면 여기를 고친다 |
|---|---|---|---|
| 표현 | `api.py`, `main.py`, 공통 `problems.py`, 12단계부터 `request_context.py`(요청 번호를 받는 규칙과 문맥), 13단계부터 `access.py`, `http_security.py`, 14단계부터 명령줄 `worker.py`, `scheduler.py`, 15단계부터 `health.py`, 배포 명령줄 `pipeline.py`, 16단계부터 `load_shed.py`, 20단계 `split/*/app.py`(서비스마다 HTTP), `split/notify/worker.py`(소비자), 22단계 `split/rental/app.py`의 이벤트 목록 주소, 23단계 `changes/app.py`(판마다 읽고 쓰는 칸이 다른 회원 서비스, 칸을 보는 준비 확인)와 `changes/router.py`(비율을 바꾸는 프록시), 24단계 `split/observe/metrics.py`의 `install`(요청 지표 미들웨어와 `/metrics`) | 주소, 요청 모양 검사, 응답과 오류 응답 모양. 6단계부터 요청에서 토큰 꺼내기, 쿠키 속성, CSRF 헤더 확인. 7단계부터 목록의 조회 값 검사, Link 헤더. 8단계부터 `versions.py`(버전 헤더 해석, Deprecation·Sunset 값), `schemas.py`(문서에 적는 응답 모양과 오류, 예시). 9단계부터 `http_cache.py`(ETag, 조건부 요청, Cache-Control 값), `limits_http.py`(429 응답, RateLimit 헤더, 클라이언트 IP), `http_policy.py`(캐시와 제한 설정). 10단계부터 결제 주소, `Idempotency-Key` 헤더 읽기, 결제 상태에 따른 응답(201, 202, 502, 503), 결제 설정 검사(`main.py`), 명령줄 대조 작업(`reconcile.py`). 11단계는 `rest_api.py`(리소스 주소와 홈 화면 묶음 주소), `graphql_api.py`(스키마, 리졸버, DataLoader, 깊이·별칭·비용 제한), `grpc_api.py`(`library.proto`의 서비스 구현, 상태 코드 대응), `auth_header.py`(Bearer 토큰 꺼내기). 12단계부터 가장 바깥 미들웨어에서 요청 번호, 접근 로그, 놓친 예외를 500으로 바꾸기, 오류 응답의 `request_id`. 13단계부터 주소마다 누가 쓸 수 있는지 적은 권한 표와 앱을 만들 때의 대조, 본문 크기 제한, 보안 헤더, CORS 출처와 문서 공개 설정. 14단계부터 202와 작업 주소(`Location`), 작업 상태 주소, 응답 뒤 백그라운드 보내기, 작업자·중계·소비자·스케줄러 명령줄. 15단계부터 상태 확인 주소(살아 있음, 준비됨)와 지표 주소(`/metrics`), 파이프라인 단계 순서. 16단계부터 동시 처리 수 상한과 503 `overloaded`, 꺼진 기능의 503 `feature-off`, DB 문장 시간 초과의 503 `db-slow`, 그 밖의 문장 취소의 503 `db-canceled`, 처리 중 DB 연결이 끊긴 503 `db-unavailable`, DB 오류 503의 처리 여부(`outcome`)와 요청 종류별 다시 보내는 법, 연결 묶음 지표 | 주소, 요청이나 응답 필드, 상태 코드, 토큰을 받는 방법, 페이지 크기 상한, 버전별 응답 모양, 폐지 예고 날짜, ETag 만드는 법, max-age, 요청 수 제한의 열쇠(회원, IP), 결제 상태마다 돌려줄 상태 코드, 시간 제한과 재시도 설정값, GraphQL 필드와 제한 값, protobuf 메시지 |
| 응용 | `services.py`, 5단계의 `retrying.py`, `reports.py`, 6단계부터 `auth_service.py`, 10단계부터 `payment_service.py`, 14단계부터 `notification_service.py`, 15단계부터 배포 흐름 `deploy/bluegreen.py`, 16단계 실험 순서 `experiment.py`, 18단계부터 `book_cache.py`, 19단계 샤딩 실험 `shard_demo.py`, 20단계 `split/*/service.py`(결제 한 건, 대여와 결제 요청의 흐름), 22단계 `split/readmodel/worker.py`(읽기 모델 소비자: 처리 뒤 ack, 실패 큐, 되돌리기), 23단계 실험 순서 `experiment.py`(넓히기 → 좁히기 걸음, 카나리 판단 구간) | 작업 하나의 흐름 조립, 트랜잭션 범위, 직렬화 실패 때 다시 하기, 조회 화면용 목록. 6단계부터 로그인, 토큰 발급과 확인, 로그아웃, 계정 정지. 7단계부터 목록 나누기 흐름(한 개 더 읽기, 커서 만들기). 8단계부터 계정에 고정된 API 버전 정하기. 9단계부터 "읽은 판일 때만 고치기"(조건 확인과 조건부 저장). 10단계부터 결제 흐름(멱등 키 확인, 결제 서비스 호출과 재시도, 전체 마감, 결과 기록, 대조 작업). 11단계는 세 표현 계층이 함께 부르는 조회(홈 화면 묶음, 회원별 조회의 권한 확인, 공개 조회). 14단계부터 대여와 같은 트랜잭션에서 알림 작업 넣기(아웃박스), 작업자 한 번(잡기, 보냄 기록 확인, 보내기, 끝내기), 브로커 소비자의 판단, 중계, 스케줄러. 15단계부터 파랑-초록 배포 순서(새 색 띄우기, 준비 확인, 스모크, 넘기기, 지켜보기, 되돌리기). 18단계부터 책 한 권 읽기의 캐시 흐름(cache-aside, 한꺼번에 몰림 막기 네 가지, 커밋 뒤 무효화와 실패한 무효화 다시 보내기). 19단계부터 읽기마다 종류를 붙여 저장소의 `read()`로 읽는다 | 작업 순서, 한 요청에서 함께 처리할 일, 인증 방식(세션, JWT), 재시도를 어느 실패에 몇 번 할지, 외부 호출을 트랜잭션 밖에 둘지 |
| 도메인 | `domain.py`, `ports.py`, 20단계 `split/kernel/`(남은 시간, 재시도와 예산, 회로 차단기, 동시 호출 상한, 내부 토큰, 요청 번호)와 `split/*/domain.py`, 21단계 `split/rental/saga.py`(사가 단계와 보상 규칙), `split/*/ports.py`, 22단계 `split/events/envelope.py`(이벤트 판, 변환기, 칸 번호)와 `split/readmodel/domain.py`(순번 비교, 상태 차이로 권수 고치기), 23단계 `changes/plan.py`(표 구조 단계와 같이 돌아도 되는 앱 판, 계획 검사), `changes/canary.py`(카나리 상태 기계), `layered/rollout.py`(회원별 플래그 규칙, 해시 칸), 24단계 `split/observe/slo.py`(오류 예산, 소진 속도, 여러 창 경보 판단)와 `split/kernel/reconnect.py`(브로커에 다시 붙을 때 기다리는 시간) | 업무 값과 규칙, 저장소와 도구의 약속. 6단계부터 권한 규칙(관리자만, 본인 또는 관리자만). 7단계부터 필터, 허용하는 정렬, 커서 내용 검사. 9단계부터 `ratelimit.py`(고정 구간, 미끄러지는 기록, 미끄러지는 칸 근사, 토큰 버킷 계산)와 412·428 오류. 10단계부터 `payments.py`(결제 상태 기계, 금액 범위, 멱등 키 형식, 요청 지문), `resilience.py`(재시도 간격, 재시도해도 되는 실패, 회로 차단기), 결제 서비스의 약속(`ports.PaymentGateway`와 실패 종류). 11단계는 연체일, 연체료, 추천, 본인 또는 관리자 규칙, 토큰 확인의 약속(`ports.TokenVerifier`). 14단계부터 `notifications.py`(작업 상태, 중복 막기 열쇠, Message-ID, 메일 내용, 실패 뒤 다음 상태, 현지 달력으로 반납 알림 날짜 고르기)와 메일·브로커의 약속(`ports.Mailer`, `ports.MessageBus`). 15단계부터 배포를 이어 갈지 되돌릴지 정하는 규칙 `deploy/gate.py`(5xx 비율, p99). 16단계부터 부하 시험 기록의 구간 계산과 한계 판정 `load/analyze.py`. 18단계부터 `cache_policy.py`(캐시 수명과 지터, 신선함, 확률적 조기 갱신, 판 비교)와 캐시 저장소의 약속(`ports.CacheStore`). 19단계부터 `read_routing.py`(읽기 종류별로 주 DB와 복제본 중 어디서 읽을지, 복제본 고르기, 지연 계산, sticky 쿠키와 LSN 토큰)와 `sharding.py`(샤드 고르기, 샤드 번호를 넣은 번호, 여러 샤드 목록 합치기) | 대여 한도 같은 업무 규칙, 캐시 수명과 옛 값을 받지 않는 규칙, 누가 무엇을 할 수 있는지, 허용하는 정렬 기준, 결제 상태가 바뀔 수 있는 길, 재시도 간격 계산 |
| 인프라 | `sqlite_repo.py`, `memory_repo.py`, 5단계부터 `pg_repo.py`와 `migrations/`, 6단계부터 `passwords.py`, `jwt_codec.py`, 7단계부터 `cursor_codec.py`, 8단계는 마이그레이션 0005, 9단계부터 `counter_store.py`(메모리, PostgreSQL 카운터)와 마이그레이션 0006, 10단계부터 `payment_gateway.py`(httpx로 결제 서비스 호출), `memory_gateway.py`(시험용 가짜 결제 서비스)와 마이그레이션 0007. 11단계는 `pg_repo.py`와 `schema.sql`, `memory_repo.py`, `tokens.py`(JWT), `clock.py`(고정 시계), 12단계부터 `logging_setup.py`(JSON 로그 형식, 요청 번호 붙이기, 가리는 필터)와 서버 실행 설정 `log_config.json`, 14단계부터 마이그레이션 0010, `smtp_mailer.py`, `memory_mailer.py`, `rabbit_bus.py`, 15단계부터 `env_secrets.py`(비밀 값 파일), 배포 도구 `deploy/ops.py`(docker compose, Caddy, HTTP 확인), `deploy/backup.py`, `Dockerfile`, `deploy/compose.yml`, 16단계부터 `flags.py`(기능 스위치 파일), `passwords.py`의 해시 동시 계산 묶기(`LimitedHasher`), 부하 시험 묶음 `load/compose.yml`과 `load/stack.py`(Docker, Toxiproxy, k6), 20단계 `split/*/repo_pg.py`, `split/rental/payments_http.py`(결제 서비스 HTTP 클라이언트), `split/rental/outbox_relay.py`, `split/compose.yml`과 `split/Caddyfile`, 21단계 `split/points/repo_pg.py`, `split/rental/points_http.py`, `split/kernel/faults.py`(실험용 장애 주입), 22단계 `split/readmodel/repo_pg.py`, `layered/cache_outbox.py`(캐시 무효화 중계)와 마이그레이션 0011, 23단계 `changes/schema.py`(표 구조 바꾸기, `lock_timeout` 다시 하기, 나눠 채우기), `layered/flags.py`의 회원별 규칙 읽기, `changes/compose.yml`, 24단계 `split/observe/tracing.py`(OpenTelemetry 설정, 메시지 머리글로 추적 잇기, 로그의 trace_id), `split/observe/metrics.py`(지표 정의), `split/observe-config/`(수집기, Prometheus 규칙) | DB 읽기와 쓰기, 잠금과 격리 수준, 표 구조 변경. 6단계부터 비밀번호 해시 계산, JWT 서명과 확인. 7단계부터 목록 SQL(OFFSET, 키셋), 커서 서명과 확인. 10단계부터 멱등 키 행 자리 잡기(`ON CONFLICT DO NOTHING`), 결제 상태 조건부 변경, httpx 시간 제한 네 가지, 실패를 "보내지 못함·거절·바쁨·결과 모름"으로 나누기. 12단계부터 로그 한 줄의 모양과 비밀 값 가리기, 결제 서비스 호출에 요청 번호 헤더 싣기. 14단계부터 작업 표 잡기(`SKIP LOCKED`, 임대, 시도 수 상한), 잡은 시도일 때만 임대 늘리기와 끝내기, SMTP 실패 나누기, RabbitMQ 큐(환경마다)·ack·prefetch. 15단계부터 준비 확인 SQL, 이미지와 컨테이너 설정, 백업과 복원. 18단계부터 캐시 저장소 `cache_memory.py`, `cache_redis.py`(Lua 판 비교, 잠금, 시간 제한, 회로 차단기, 무효화 알림 듣기), `cache_tiered.py`와 잠그지 않는 읽기 `peek_book`. 19단계부터 `replicas.py`(복제본 연결 묶음, 상태 확인, 회로 차단기)와 `pg_repo.read()`(복제본에서 읽기, 실패하면 주 DB, 커밋한 WAL 위치 적기) | 표 구조(마이그레이션 추가), 캐시 서버와 키 이름, SQL, 잠금 방식, 해시 알고리즘과 설정, 정렬용 인덱스, 결제 서비스 주소와 요청 모양, 상태 코드를 실패 종류로 나누는 규칙 |

의존 방향: 표현 → 응용 → 도메인. 인프라는 도메인의 약속(`ports.py`)을 구현한다. 도메인은 다른 계층을 가져다 쓰지 않는다. 비교용인 한 파일 구조(`mixed_app.py`)와 중간안(`thin/`)은 일부러 이 규칙을 따르지 않는다.

## 문서를 고치고 HTML로 보는 방법

원본은 md 파일이다. 읽을 때는 같은 이름의 HTML 파일을 브라우저로 연다.

md를 고친 뒤에는 `api` 폴더에서 아래 명령으로 HTML을 다시 만든다.

```
python tools/build_html.py
```

- 처음 한 번은 `python -m pip install --user markdown`으로 변환 패키지를 설치한다. 가상환경 안이라면 `--user` 없이 설치한다.
- `README.md`는 `index.html`이 된다.
- 이름이 `_`로 시작하는 파일(틀)은 변환하지 않는다.

## 폴더 안내

| 위치 | 내용 |
|---|---|
| `README.md` | 이 문서. 학습 구성, 방법, 진행 상황 |
| `00-design-questions.md` | 선택 기준 질문과 묶음별 "할 수 있어야 하는 일" |
| `번호-주제.md` | 단계별 정리 문서 (원본) |
| `_template.md` | 단계 정리 틀. 새 단계를 시작할 때 복사한다 |
| `lab/requirements.txt` | 예제 코드에 필요한 패키지와 확인한 버전 |
| `lab/s번호_주제/` | 단계별 예제 서비스 코드, 시험, 실험 스크립트, 실험 결과 |
| `assets/style.css` | HTML 페이지가 함께 쓰는 스타일 |
| `tools/build_html.py` | md를 HTML로 바꾸는 스크립트 |

## 함께 읽을 자료

- HTTP 표준: [RFC 9110 HTTP Semantics](https://www.rfc-editor.org/rfc/rfc9110)
- [FastAPI 공식 문서](https://fastapi.tiangolo.com/)
- 실제 API 비교용: [GitHub REST API 문서](https://docs.github.com/en/rest), [Stripe API 문서](https://docs.stripe.com/api)
- 보안: [OWASP API Security Top 10](https://owasp.org/API-Security/)
- 3부 중심 책: 『데이터 중심 애플리케이션 설계』(Martin Kleppmann). DB 폴더와 같은 책이다.
- 회사 기술 블로그의 장애·구조 변경 사례. 단계별로 찾아서 정리 문서의 "실제 사례"에 적는다.
