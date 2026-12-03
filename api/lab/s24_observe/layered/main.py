"""구조 B의 시작점: 계층들을 조립해 앱을 만든다. 표현 계층에 속한다.

19단계: 읽기 복제본으로 읽기 나누기(19-scale.md)
- 저장소(pg_repo.PgRepository.read)가 읽기 종류마다 주 DB 와 복제본 중 어디서 읽을지 고른다. 규칙은 도메인 read_routing.py,
  복제본 연결과 상태 감시는 인프라 replicas.py. 트랜잭션 안의 읽기, 대여·결제·인증 판단은 늘 주 DB
- 자기 쓰기 읽기 보장(BOOKS_READ_YOUR_WRITES): sticky 면 쓴 요청의 응답에 쿠키 books_recent_write(주 DB 에서 읽을 마지막 시각)를,
  lsn 이면 응답 헤더 Books-Write-LSN(커밋한 뒤 주 DB 의 WAL 위치)을 준다. 다음 요청이 쿠키나 Books-Read-After 헤더로 돌려주면
  그 조건에 맞는 곳에서 읽는다(ReadConsistency 미들웨어)
- 지표: db_reads_total{target,reason}(읽기가 어디로 갔고 왜), replica_up, replica_lag_ms, replica_breaker_state

19단계 환경 변수(값이 틀리면 서버를 켤 때 멈춘다)
- BOOKS_READ_REPLICAS:       쓸 복제본 수(기본 0 = 모든 읽기를 주 DB 로). BOOKS_REPLICA_URLS 의 앞에서부터 고른다
- BOOKS_REPLICA_URLS:        "이름=주소" 를 줄바꿈이나 빈칸으로 나눈 목록. 비밀번호가 들어가므로 _FILE 로 받는다
- BOOKS_REPLICA_MAX_LAG_MS:  이보다 늦은 복제본으로는 읽기를 보내지 않는다(기본 1000)
- BOOKS_READ_YOUR_WRITES:    off(기본) / sticky / lsn
- BOOKS_STICKY_WINDOW:       sticky 쿠키가 주 DB 로 보내는 초(기본 5)
- BOOKS_SYNC_COMMIT:         주 DB 연결의 synchronous_commit(기본: DB 설정 그대로). remote_apply 는 주 DB 의 synchronous_standby_names 와 함께 쓴다
- BOOKS_REPLICA_POOL_SIZE:   복제본마다의 연결 묶음 크기(기본: BOOKS_POOL_SIZE)
- BOOKS_REPLICA_POLL:        복제본 상태를 묻는 간격 초(기본 0.2)
- BOOKS_REPLICA_BREAKER:     복제본 회로 차단기 "연속 실패 수/쉬는 초"(기본 3/5)

18단계: 캐시 계층(책 한 권 읽기 GET /books/{id})
- 응용 계층 book_cache.BookCache(cache-aside)에 저장소를 하나 골라 끼운다: 메모리(cache_memory), Redis(cache_redis), 2단(cache_tiered)
- 책을 고치거나 지우면 커밋한 뒤에 캐시를 지운다(services.change_book, delete_book). 판 번호로 옛 값이 다시 들어가는 것을 막는다
- 읽기 전용 조회는 행을 잠그지 않는다(repo.peek_book). BOOKS_READ_LOCK=1 은 17단계까지처럼 잠그는 실험용 설정이다
- 지표: book_cache_events_total{event}, 2단 캐시의 1단·2단 적중, Redis 회로 차단기 상태, 다시 보낼 무효화 수
- /_debug/reset 은 캐시도 비운다(표를 비우면 책 번호를 1부터 다시 쓰기 때문)

18단계 환경 변수(값이 틀리면 서버를 켤 때 멈춘다)
- BOOKS_BOOK_CACHE:            off(기본) / memory / redis / tiered
- BOOKS_BOOK_CACHE_TTL:        신선한 시간(초, 기본 60). 지터만큼 무작위로 줄인다
- BOOKS_BOOK_CACHE_JITTER:     0–0.5(기본 0.1). 0.1 이면 수명을 0–10% 무작위로 줄여 같이 채운 키가 같이 만료되지 않게 한다
- BOOKS_BOOK_CACHE_STALE:      신선한 시간이 지난 뒤 옛 값을 줄 수 있는 초(기본 0). swr 이면 0 보다 커야 한다
- BOOKS_BOOK_CACHE_PROTECT:    한꺼번에 몰림 막기. none / lock(기본) / xfetch / swr (book_cache.py 머리말)
- BOOKS_BOOK_CACHE_LOCAL_TTL:  2단 캐시의 1단(메모리) 수명 초(기본 2). 다른 서버의 무효화 알림을 놓쳤을 때 옛 값을 줄 수 있는 최대 시간
- BOOKS_BOOK_CACHE_LOCAL_ITEMS: 메모리 캐시에 넣을 최대 책 수(기본 10000). 넘으면 가장 오래 안 쓴 것부터 버린다
- BOOKS_REDIS_URL:             Redis 주소(기본 redis://api:api@127.0.0.1:6390/0, api-lab 의 실습용 Redis). _FILE 로도 받는다
- BOOKS_REDIS_TIMEOUT:         Redis 명령 하나를 기다리는 최대 밀리초(기본 50) 또는 off(끝없이 기다림. 실험용)
- BOOKS_REDIS_BREAKER:         Redis 회로 차단기 "연속 실패 수/쉬는 초"(기본 5/10) 또는 off
- BOOKS_CACHE_ENV:             키 접두사의 환경 이름(기본: DB 이름). 같은 Redis 를 쓰는 환경끼리 키가 섞이지 않게 한다
- BOOKS_CACHE_OUTBOX:          0(기본) / 1(22단계: 책을 고치는 트랜잭션 안에서 무효화도 표에 적고, 뒤에서 중계가 다시 보낸다. 캐시를 켰을 때만)
- BOOKS_CACHE_OUTBOX_INTERVAL: 그 중계가 표를 보는 간격 초(기본 0.2)
- BOOKS_READ_LOCK:             0(기본) / 1(실험 0 전용: 읽기 전용 조회도 FOR UPDATE 로 잠근다)

16단계: 부하 시험과 장애 실험
- 넘치는 요청 덜어 내기(load_shed.py): 서버 한 대의 동시 처리 수 상한. 넘으면 처리하지 않고 503 overloaded + Retry-After
- 기능 끄기 스위치(flags.py): 결제 등록, 반납 알림 요청을 서버를 다시 켜지 않고 끈다(503 feature-off)
- DB 문장 시간 제한(BOOKS_DB_STATEMENT_TIMEOUT): 넘으면 503 db-slow. 새 연결을 맺을 때의 시간 제한은 5초
- 처리 중 DB 연결이 끊기면 503 db-unavailable(전에는 500)
- 비밀번호 해시 동시 계산 수 묶기(passwords.LimitedHasher, 기본 끔): 시도했지만 부하 시험에서 효과가 없었다(16-load.md 실험 5-3)
- 지표: 연결 묶음(db_pool_size, db_requests_waiting, db_requests_wait_ms_total 등)과 동시 처리 수(http_inflight, http_shed_total)

16단계 환경 변수(값이 틀리면 서버를 켤 때 멈춘다)
- BOOKS_MAX_INFLIGHT:         동시 처리 수 상한(1–99999) 또는 off(기본)
- BOOKS_SHED_RETRY_AFTER:     덜어 낸 503 의 Retry-After 초(기본 1)
- BOOKS_FLAGS_FILE:           기능 스위치 JSON 파일 경로(예: {"payments": false}). 없으면 모두 켜짐
- BOOKS_DB_STATEMENT_TIMEOUT: DB 문장 하나의 최대 밀리초(1–999999) 또는 off(기본)
- BOOKS_HASH_CONCURRENCY:     한 프로세스에서 동시에 도는 비밀번호 해시 계산 수(1–99) 또는 off(기본). 해시 설정은 그대로다

15단계: 배포, 자동화, 복구
- 상태 확인 주소(health.py): GET /health/live(살아 있음, DB 를 보지 않음), GET /health/ready(DB 접속과 마이그레이션 번호)
- 지표: GET /metrics(Prometheus 형식). 요청 수, 걸린 시간 분포를 주소 틀로 묶는다. 아래 request_id_and_access_log 가 기록한다
- 세 주소는 요청 수 제한을 받지 않고 문서(OpenAPI)에 넣지 않는다. 권한 표의 정책은 probe 다
- 비밀 값(BOOKS_DATABASE_URL, BOOKS_JWT_SECRET, BOOKS_CSRF_SECRET, BOOKS_CURSOR_SECRET, BOOKS_SEED_PASSWORD)은
  이름 뒤에 _FILE 을 붙여 파일 경로로도 받는다(env_secrets.py. Docker secrets 가 /run/secrets/ 에 둔 파일)

15단계 환경 변수
- BOOKS_VERSION:          이미지에 구운 버전(git 커밋). /health/live 와 지표 app_info 에 싣는다(기본 dev)
- BOOKS_STARTUP_SCHEMA:   stop(기본): 서버를 켤 때 표 구조가 맞지 않으면 멈춘다(10단계부터의 동작) /
                          wait: 멈추지 않고 뜬 채로 /health/ready 가 503 을 답한다. 업무 요청도 503(storage-not-ready)이다.
                          컨테이너에서 쓴다. 멈추면 컨테이너 관리자가 끝없이 다시 시작해(재시작 반복) 원인이 로그 사이로 묻힌다
- BOOKS_METRICS:          on(기본) / off: /metrics 를 404 로. 앞에서 지표 주소를 막아 줄 프록시가 없는 공개 포트에서 끈다

14단계: 작업 큐와 메시지 큐(대여 확인 메일, 반납 알림)
- 알림 응용 서비스(NotificationService)와 메일(SmtpMailer, 이 컴퓨터의 가짜 SMTP 서버만)을 여기서 조립한다
- POST /rentals/{rental_id}/reminders(202 + Location: /jobs/{job_id}), GET /jobs/{job_id}(작업 상태)
- 대여 확인 메일을 보내는 방식(BOOKS_NOTIFY_MODE): queue(기본. 대여와 같은 트랜잭션에서 작업 표에 넣는다, 아웃박스),
  inline(요청 안에서 보낸다), background(응답 뒤 같은 프로세스에서 보낸다. 서버가 죽으면 사라진다). 비교 실험용이다
- 메일은 서버가 아니라 작업자(worker.py)가 보낸다. 반납 하루 전 알림은 스케줄러(scheduler.py)가 작업 표에 넣는다

14단계 환경 변수
- BOOKS_NOTIFY_MODE:      queue(기본) / inline / background
- BOOKS_SMTP_HOST, BOOKS_SMTP_PORT, BOOKS_SMTP_TIMEOUT: 메일 서버(기본 127.0.0.1:8280, 5초). 이 컴퓨터가 아니면 서버가 뜨지 않는다
- BOOKS_JOB_MAX_ATTEMPTS: 작업 하나의 최대 시도 수(기본 5, 1–20). 넘으면 실패 보관함(dead)
- BOOKS_JOB_LEASE:        작업자가 잡은 작업의 임대 시간(초, 기본 30). 이 안에 끝내지 못하면 다른 작업자가 다시 잡는다
- BOOKS_JOB_BACKOFF_BASE, BOOKS_JOB_BACKOFF_CAP: 다시 넣는 간격(초, 기본 1과 60. 1, 2, 4… 에 전체 지터)
- BOOKS_NOTIFY_TZ:        날짜를 세는 현지 달력(기본 Asia/Seoul). 반납 알림은 이 달력으로 "기한 전날"에 보내고, 메일의 날짜도 이 달력이다
- BOOKS_NOTIFY_ENV:       환경 이름(기본: DB 이름). 브로커 큐 이름(notify.<환경>.jobs)과 Message-ID 를 환경마다 나눈다
- BOOKS_JOB_REPUBLISH_AFTER: 브로커 방식에서 published 로 적은 뒤 이 초 동안 변화가 없으면 중계가 다시 넘긴다(기본 300, BACKOFF_CAP 보다 커야 함)

13단계: API 보안 전체 점검(OWASP API Security Top 10 2023 기준)
- 권한 표(access.py): 앱을 만들 때 모든 주소가 표에 있는지 확인하고(없으면 멈춤), OpenAPI 에 x-access 로 적는다
- 본문 크기 제한(http_security.BodyLimit, 413), 보안 헤더(X-Content-Type-Options, CSP frame-ancestors, HSTS)
- CORS 는 BOOKS_CORS_ORIGINS 에 적은 출처만 허용한다(기본: 없음). 문서 주소는 BOOKS_DOCS=off 로 끌 수 있다
- 결제 서비스 주소는 https 여야 한다(이 컴퓨터 안의 주소 127.0.0.1, localhost, ::1 만 http 를 받는다)
- 실습용 주소(/_debug/*)는 BOOKS_DEBUG_ROUTES=1 이어도 관리자만 쓴다. 켜면 서버를 켤 때 WARNING 로그를 남긴다(표를 비우는 주소가 열리므로)

13단계 환경 변수
- BOOKS_MAX_BODY_BYTES: 요청 본문 상한(바이트, 기본 65536). off 면 제한 없음(실험용)
- BOOKS_CORS_ORIGINS:   다른 출처의 브라우저 페이지에 허용할 출처 목록(쉼표로 나눔, 예: https://app.example.com). 기본은 빈 값
- BOOKS_DOCS:           public(기본) / off. off 면 /docs, /redoc, /openapi.json 이 없다

12단계: 시험 정리와 로그
- request_id_and_access_log 미들웨어(가장 바깥): 요청 추적 번호(X-Request-ID)를 받거나 만들어 응답 헤더와 오류 응답에 싣고,
  요청마다 접근 로그 한 줄(library.access)을 남기고, 놓친 예외를 500 으로 바꾼다(스택은 로그에만)
- 로그 설정은 앱 코드가 하지 않는다. 서버는 uvicorn 의 --log-config log_config.json 으로 JSON 로그를 쓴다(logging_setup.py)
- uvicorn 의 자체 접근 로그는 끈다(--no-access-log). 주소 틀과 요청 번호가 있는 이 앱의 접근 로그와 겹치기 때문이다

10단계: 시간 제한, 재시도, 중복 요청 막기
- 결제 응용 서비스(PaymentService)를 만든다. 결제 서비스 호출(HttpPaymentGateway, 인프라)과 재시도 정책, 회로 차단기를 여기서 고른다
- 결제 설정(아래 10단계 환경 변수)도 서버를 켤 때 검사한다. 틀리면(빈 문자열, 0, 음수 포함) 서버가 뜨지 않는다
- 실습용 주소 POST /_debug/reconcile: 대조 작업을 한 번 돌린다(운영이라면 따로 도는 작업이다. reconcile.py)

10단계 환경 변수
- BOOKS_PAYMENT_URL:              결제 서비스 주소(기본 http://127.0.0.1:8180, 이 컴퓨터의 가짜 결제 서비스). ASCII 호스트와 포트, 쿼리·조각 없음을 켤 때 검사한다
- BOOKS_PAYMENT_CONNECT_TIMEOUT:  연결을 맺을 때까지 기다리는 최대 초(기본 1). off 면 끝없이 기다린다(실험용)
- BOOKS_PAYMENT_READ_TIMEOUT:     응답 데이터 한 덩어리를 기다리는 최대 초(기본 2). off 가능
- BOOKS_PAYMENT_WRITE_TIMEOUT:    요청 데이터 한 덩어리를 보내는 최대 초(기본 2). off 가능
- BOOKS_PAYMENT_POOL_TIMEOUT:     결제 서비스 연결 묶음에서 연결을 빌릴 때까지 기다리는 최대 초(기본 1). off 가능
- BOOKS_PAYMENT_DEADLINE:         결제 한 번에 쓸 전체 시간(재시도와 기다림 포함, 기본 5초). off 가능
- BOOKS_PAYMENT_RETRY:            "방식:최대 시도 수". 방식은 none, immediate, exponential, full_jitter. 기본 full_jitter:3
- BOOKS_PAYMENT_GATEWAY_KEYS:     1(기본): 결제 서비스에 멱등 키를 보낸다 / 0(실험용): 보내지 않는다. 0 이면 "결과를 모름"은 재시도하지 않는다
- BOOKS_PAYMENT_BREAKER:          "연속 실패 수/쉬는 초"(기본 5/10) 또는 off
- BOOKS_PAYMENT_CALL_IN_TX:       1(잠금 비교 실험 전용)이면 결제 서비스를 부르는 동안 DB 트랜잭션을 열어 둔다. 기본 0.
                                  결제가 두 번 될 수 있어 BOOKS_DEBUG_ROUTES=1 일 때만 받는다(아니면 서버가 뜨지 않음)
- BOOKS_RECONCILE_MIN_AGE:        대조 작업이 볼 결제의 최소 나이(초, 기본 30). 전체 마감(BOOKS_PAYMENT_DEADLINE)보다 길고 30일(2592000) 이하
- BOOKS_IDEMPOTENCY_TTL:          멱등 키 보관 시간(초, 기본 86400 = 24시간, 최대 2592000 = 30일). 대조 작업이 지난 키를 지운다

9단계: HTTP 캐시와 요청 수 제한
- HTTP 설정(http_policy.HttpPolicy)을 환경 변수로 만든다(아래 9단계 환경 변수). 잘못된 값이면 서버를 켤 때 멈춘다
- rate_limit 미들웨어: 가장 바깥에서 요청마다 열쇠(회원 또는 IP)로 한도를 확인한다. 넘으면 처리 함수까지 가지 않고 429.
  허용한 응답에도 RateLimit, RateLimit-Policy 헤더(IETF 초안)를 붙인다. 실습용 주소(/_debug)는 세지 않는다
- 문서: 모든 주소에 429 를, 500 을 뺀 모든 응답에 RateLimit 헤더를 적는다

8단계: 앱을 create_app(버전 방식)으로 만든다. 버전 방식마다 라우터를 붙이는 법(mount_versions)과
응답에 붙는 버전 헤더(version_headers 미들웨어)가 다르다. 실험과 시험은 create_app 으로 네 방식을 모두 만든다.

조립 순서: 인프라(저장소, 비밀번호 해시, JWT) → 응용(LibraryService, AuthService) → 표현(라우터와 오류 처리기).
어떤 구현을 쓸지는 이 파일 한 곳에서만 정한다.

환경 변수로 구성을 고른다.
- BOOKS_VERSIONING:     path(기본) / header / date / none   (8단계, versions.py 머리말 참고)
- BOOKS_STORE:          pg(기본) / memory
- BOOKS_LOCK_MODE:      none / for_update(기본)   (pg 일 때만)
- BOOKS_DATABASE_URL:   PostgreSQL 주소(기본: api-lab 의 5470번 포트, DB library_s24)
- BOOKS_POOL_SIZE:      연결 묶음의 최대 연결 수(기본 10)
- BOOKS_POOL_TIMEOUT:   연결을 빌리려고 기다리는 최대 초(기본 30). 넘으면 503 + Retry-After
- BOOKS_AUTH_MODE:      session(기본) / jwt / jwt_denylist   (auth_service.py 머리말 참고)
- BOOKS_ACCESS_TTL:     JWT 접근 토큰 수명(초, 기본 900)
- BOOKS_SESSION_TTL:    세션 수명(초, 기본 28800)
- BOOKS_JWT_SECRET:     JWT 서명 키(32바이트 이상). 없으면 서버를 켤 때마다 무작위로 만든다
- BOOKS_CSRF_SECRET:    CSRF 토큰을 만드는 키. 없으면 서버를 켤 때마다 무작위로 만든다(다시 켜면 쿠키 로그인은 다시 해야 한다)
- BOOKS_CURSOR_SECRET:  목록 커서에 서명하는 키(32바이트 이상). 없으면 서버를 켤 때마다 무작위로 만든다
                        (다시 켜면 예전 커서는 모두 422. 서버를 여러 대 띄우면 모두 같은 키를 줘야 한다)
- BOOKS_HIDE_FOREIGN:   1(기본): 남의 대여 기록에 404 / 0: 403
- BOOKS_TRUST_REQUEST_ID: 12단계. 1 이면 클라이언트가 보낸 X-Request-ID 를 그대로 쓴다(형식이 맞을 때). 0(기본)이면 늘 서버가 만든다.
                        번호를 붙여 주는 믿는 프록시 뒤에서만 켠다(비밀 값이 이 헤더로 들어오면 로그와 결제 서비스까지 가기 때문)
- BOOKS_DEBUG_ROUTES:   1 이면 실습용 주소(POST /_debug/reset, GET /_debug/stats, POST /_debug/reconcile)를 연다. 없으면 404 다.
                        13단계부터 켜도 관리자 토큰(Authorization: Bearer)이 있어야 한다. 처음 예제 데이터는 setup_db.py --seed 로 넣는다
                        표를 비우고 예제 회원을 다시 만드는 주소라 실습할 때만 켠다
- BOOKS_SEED_PASSWORD:  POST /_debug/reset 이 예제 회원 세 명(관리자 포함)에게 똑같이 줄 비밀번호. 없으면 예제 회원은 로그인할 수 없다.
                        실제 비밀번호를 쓰지 말고, 이 실습에서만 쓰는 값을 직접 정한다

9단계 환경 변수(값이 틀리면, 빈 문자열을 포함해, 서버를 켤 때 멈춘다)
- BOOKS_CACHE_MAX_AGE:    로그인하지 않은 책 읽기 응답의 max-age 초(0–86400, 기본 0). 0 이면 Cache-Control: no-cache
- BOOKS_LIST_ETAG:        hash(기본, 본문 해시) / summary(실험용, 목록 요약)
- BOOKS_REQUIRE_IF_MATCH: 1 이면 책 고치기(PUT, PATCH)에 ETag 를 담은 If-Match 가 없을 때 428("*" 나 날짜 조건만으로는 안 된다).
                          0(기본)이면 조건 없이도 고친다
- BOOKS_RATE_LIMIT:       모든 요청의 제한. "방식:한도/초" 또는 off. 기본 token_bucket:120/60(120개까지 몰아 보낼 수 있고 초당 2개씩 찬다).
                          방식은 fixed, sliding_log, sliding_counter, token_bucket
- BOOKS_LOGIN_LIMIT:      로그인 시도 제한(이메일마다). 기본 fixed:10/300(5분에 10번). off 면 끔
- BOOKS_RATE_STORE:       memory(기본, 서버마다 따로 셈) / pg(서버 여러 대가 PostgreSQL 카운터를 함께 씀, fixed 방식만) /
                          pg_naive(실험용, 읽고 쓰기를 따로 해서 경쟁 상태가 있다)
- BOOKS_CLIENT_IP:        peer(기본, 연결 상대 주소) / trusted(BOOKS_TRUSTED_PROXIES 의 프록시가 보낸 X-Forwarded-For 만 믿음) /
                          leftmost(실험용, X-Forwarded-For 맨 왼쪽 값을 믿음. 위조로 제한을 피할 수 있다)
- BOOKS_TRUSTED_PROXIES:  믿는 프록시 IP 를 쉼표로 나열(BOOKS_CLIENT_IP=trusted 일 때 필요)

실행 (s19_scale 폴더에서, PostgreSQL 을 먼저 띄우고 마이그레이션한 뒤, 가짜 결제 서비스를 먼저 띄운다):
    python fake_payment_server.py --port 8180
    python -m uvicorn layered.main:app --port 8080 --http h11 --no-proxy-headers --no-access-log --log-config log_config.json
--no-proxy-headers: uvicorn 은 기본으로 127.0.0.1 을 믿는 프록시로 보고, 앱에 넘기기 전에 X-Forwarded-For 로 연결 상대 주소를 바꾼다.
그러면 같은 컴퓨터의 클라이언트가 이 헤더를 써 넣어 요청 수 제한의 열쇠(ip:…)를 바꿀 수 있다(실험 8). 그래서 끈다.
프록시 뒤에 둘 때는 uvicorn 이 아니라 앱의 trusted 방식(BOOKS_CLIENT_IP=trusted, BOOKS_TRUSTED_PROXIES) 하나로만 X-Forwarded-For 를 믿는다(두 곳에서 따로 믿으면 어느 값이 열쇠가 되는지 헷갈린다).
"""

import ipaddress
import logging
import math
import os
import re
import secrets
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Annotated, Callable
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, Header, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from psycopg import OperationalError
from psycopg.errors import QueryCanceled
from psycopg_pool import PoolTimeout
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

import problems

from . import read_context, read_routing
from . import access, env_secrets, health, http_cache, http_security, limits_http, load_shed, logging_setup, ratelimit, request_context, schemas, versions
from .api import MAX_TOKEN_LENGTH, SESSION_COOKIE, build_router
from .auth_service import AuthService
from .cursor_codec import HmacCursorCodec
from .domain import DomainError, Principal, Unauthenticated, ensure_admin
from .http_policy import LIST_ETAG_MODES, HttpPolicy
from .jwt_codec import JwtCodec
from .passwords import Argon2Hasher, LimitedHasher
from .payment_service import PaymentService
from . import notifications as notifications_domain
from .notification_service import MODES as NOTIFY_MODES, NotificationService
from .ports import PasswordHasher, StorageNotReady
from .resilience import STRATEGIES, CircuitBreaker, RetryPolicy
from .services import LibraryService

access_log = logging.getLogger("library.access")  # 12단계: 접근 로그(요청 한 줄)
usage_log = logging.getLogger("library.versions")  # 버전별 사용량 기록. 폐지하기 전에 예전 버전을 누가 얼마나 쓰는지 센다


@dataclass
class Services:
    library: LibraryService
    auth: AuthService
    hasher: PasswordHasher
    seed_password: str | None = None
    debug_routes: bool = False
    http: HttpPolicy = field(default_factory=HttpPolicy)  # 9단계: 캐시, 고치기 조건, 요청 수 제한 설정
    payments: PaymentService | None = None  # 10단계: 연체료 결제
    reconcile_min_age: float = 30.0         # 10단계: 대조 작업이 볼 결제의 최소 나이(초)
    idempotency_ttl: float = 86400.0        # 10단계: 멱등 키 보관 시간(초)
    notifications: NotificationService | None = None  # 14단계: 알림 메일(작업 표, 메일 서버)
    _seed_hashes: dict[str, str] | None = field(default=None, repr=False)

    def seed_hashes(self) -> dict[str, str]:
        """예제 회원의 비밀번호 해시. argon2 계산은 느리므로 처음 한 번만 만들고 다시 쓴다."""
        if self._seed_hashes is None:
            from .seed import INITIAL_MEMBERS
            if self.seed_password is None:
                self._seed_hashes = {}
            else:
                # 회원마다 따로 해시하므로 소금도 회원마다 다르다(같은 비밀번호여도 저장값이 다르다)
                self._seed_hashes = {email: self.hasher.hash(self.seed_password) for _, _, email, _ in INITIAL_MEMBERS}
        return self._seed_hashes


def cursor_key_from_env() -> bytes:
    """커서 서명 키. 환경 변수가 없으면 무작위로 만들고, 있는데 32바이트보다 짧으면 멈춘다.
    서버를 켤 때(lifespan) 한 번 불러서, 잘못된 설정이 첫 요청의 500 이 아니라 시작 실패로 드러나게 한다."""
    value = env_secrets.read("BOOKS_CURSOR_SECRET")  # 15단계: BOOKS_CURSOR_SECRET_FILE(파일)로도 받는다
    if value is None:  # 빈 문자열은 "없음"이 아니라 짧은 키로 보고 아래 길이 검사에서 멈춘다
        return secrets.token_bytes(32)
    key = value.encode()
    if len(key) < 32:
        raise RuntimeError(f"BOOKS_CURSOR_SECRET 는 32바이트 이상이어야 한다(지금 {len(key)}바이트)")
    return key


@dataclass(frozen=True)
class HttpSettings:
    """9단계 환경 변수를 읽고 검사한 값. 저장소(카운터)는 아직 만들지 않는다(서버를 켤 때 검사만 하려고)."""
    max_age: int
    list_etag: str
    require_if_match: bool
    rate: tuple[str, int, int] | None
    login: tuple[str, int, int] | None
    store: str
    client_ip_mode: str
    trusted_proxies: frozenset[str]


_RATE_SPEC = re.compile(r"^([a-z_]+):(\d{1,9})/(\d{1,9})$")
RATE_STORES = ("memory", "pg", "pg_naive")


def _rate_spec(name: str, default: str) -> tuple[str, int, int] | None:
    value = os.environ.get(name, default)
    if value == "off":
        return None
    m = _RATE_SPEC.match(value)
    if m is None or m.group(1) not in ratelimit.ALGORITHMS:
        raise RuntimeError(f"{name} 는 off 또는 '방식:한도/초'(방식: {', '.join(ratelimit.ALGORITHMS)})여야 한다(지금 {value!r})")
    spec = (m.group(1), int(m.group(2)), int(m.group(3)))
    if spec[1] < 1 or spec[2] < 1:
        raise RuntimeError(f"{name} 의 한도와 초는 1 이상이어야 한다(지금 {value!r})")
    return spec


def _choice(name: str, default: str, allowed: tuple[str, ...]) -> str:
    value = os.environ.get(name, default)
    if value not in allowed:
        raise RuntimeError(f"{name} 는 {', '.join(allowed)} 중 하나여야 한다(지금 {value!r})")
    return value


def http_settings_from_env() -> HttpSettings:
    """9단계 환경 변수를 읽는다. 값이 틀리면(빈 문자열 포함) RuntimeError. 서버를 켤 때(lifespan) 한 번 불러 시작을 멈춘다."""
    raw_age = os.environ.get("BOOKS_CACHE_MAX_AGE", "0")
    if not re.fullmatch(r"\d{1,6}", raw_age) or int(raw_age) > 86400:
        raise RuntimeError(f"BOOKS_CACHE_MAX_AGE 는 0–86400 사이 정수여야 한다(지금 {raw_age!r})")
    store = _choice("BOOKS_RATE_STORE", "memory", RATE_STORES)
    rate = _rate_spec("BOOKS_RATE_LIMIT", "token_bucket:120/60")
    login = _rate_spec("BOOKS_LOGIN_LIMIT", "fixed:10/300")
    for name, spec in (("BOOKS_RATE_LIMIT", rate), ("BOOKS_LOGIN_LIMIT", login)):
        if spec is not None and store != "memory" and spec[0] != "fixed":
            raise RuntimeError(f"BOOKS_RATE_STORE={store} 는 fixed 방식만 된다({name}={spec[0]})")
    mode = _choice("BOOKS_CLIENT_IP", "peer", limits_http.CLIENT_IP_MODES)
    proxies = set()
    raw_proxies = os.environ.get("BOOKS_TRUSTED_PROXIES")
    for part in (raw_proxies or "").split(","):
        if part.strip():
            try:
                proxies.add(str(ipaddress.ip_address(part.strip())))
            except ValueError as e:
                raise RuntimeError(f"BOOKS_TRUSTED_PROXIES 에 IP 가 아닌 값이 있다: {part.strip()!r}") from e
    if raw_proxies is not None and not proxies:
        raise RuntimeError("BOOKS_TRUSTED_PROXIES 에 IP 가 하나도 없다(빈 값). 믿는 프록시가 없으면 이 변수를 지운다")
    if mode == "trusted" and not proxies:
        raise RuntimeError("BOOKS_CLIENT_IP=trusted 면 BOOKS_TRUSTED_PROXIES 에 믿는 프록시 IP 를 적어야 한다")
    require = _choice("BOOKS_REQUIRE_IF_MATCH", "0", ("0", "1")) == "1"
    return HttpSettings(int(raw_age), _choice("BOOKS_LIST_ETAG", "hash", LIST_ETAG_MODES), require, rate, login, store, mode,
                        frozenset(proxies))


def build_http_policy(settings: HttpSettings) -> HttpPolicy:
    """검사한 설정으로 HttpPolicy 를 만든다. 카운터 저장소(인프라)를 고르는 곳은 이 함수 하나다."""
    from .counter_store import MemoryCounterStore, NaivePgCounterStore, PgCounterStore
    store_class = {"memory": MemoryCounterStore, "pg": PgCounterStore, "pg_naive": NaivePgCounterStore}[settings.store]

    def limiter(spec):
        if spec is None:
            return None
        algorithm, limit, window = spec
        return ratelimit.make_limiter(algorithm, limit, window, store_class() if algorithm == "fixed" else None)

    return HttpPolicy(settings.max_age, settings.list_etag, settings.require_if_match, limiter(settings.rate),
                      limiter(settings.login), settings.client_ip_mode, settings.trusted_proxies)


def _positive_number(name: str, default: str, integer: bool = False) -> float:
    raw = os.environ.get(name, default)
    try:
        value = int(raw) if integer else float(raw)
    except ValueError:
        raise RuntimeError(f"{name} 는 {'정수' if integer else '숫자'}여야 한다(지금 {raw!r})") from None
    if not math.isfinite(value) or value <= 0:
        raise RuntimeError(f"{name} 는 0보다 큰 유한한 값이어야 한다(지금 {raw!r})")
    return value


def statement_timeout_from_env() -> int | None:
    """16단계 BOOKS_DB_STATEMENT_TIMEOUT: DB 문장 하나의 최대 시간(밀리초). off(기본)면 제한 없음. 넘으면 그 요청은 503 db-slow."""
    raw = os.environ.get("BOOKS_DB_STATEMENT_TIMEOUT", "off")
    if raw == "off":
        return None
    if not re.fullmatch(r"[1-9][0-9]{0,5}", raw):
        raise RuntimeError(f"BOOKS_DB_STATEMENT_TIMEOUT 는 1–999999 의 정수(밀리초) 또는 off 여야 한다(지금 {raw!r})")
    return int(raw)


def hash_concurrency_from_env() -> int | None:
    """16단계 BOOKS_HASH_CONCURRENCY: 한 프로세스에서 동시에 도는 비밀번호 해시 계산 수. off(기본)면 묶지 않는다."""
    raw = os.environ.get("BOOKS_HASH_CONCURRENCY", "off")
    if raw == "off":
        return None
    if not re.fullmatch(r"[1-9][0-9]?", raw):
        raise RuntimeError(f"BOOKS_HASH_CONCURRENCY 는 1–99 의 정수 또는 off 여야 한다(지금 {raw!r})")
    return int(raw)


def server_settings_from_env() -> None:
    """5–6단계 환경 변수를 서버를 켤 때 검사한다(9단계 교차검토에서 더함). 예전에는 첫 요청 때 구성을 만들며 읽어서,
    빈 문자열이나 nan 같은 값이 첫 요청의 500 이 됐다. 값이 틀리면 RuntimeError 로 서버가 뜨지 않는다."""
    from .auth_service import MODES
    from .pg_repo import LOCK_MODES
    _choice("BOOKS_STORE", "pg", ("pg", "memory"))
    _choice("BOOKS_TRUST_REQUEST_ID", "0", ("0", "1"))
    if os.environ.get("BOOKS_STORE", "pg") == "pg":
        from .pg_repo import database_url
        database_url()  # DB 주소가 비었거나 postgresql:// 가 아니면 RuntimeError(빈 문자열이면 libpq 기본값으로 접속하기 때문)
    _choice("BOOKS_LOCK_MODE", "for_update", LOCK_MODES)
    _choice("BOOKS_AUTH_MODE", "session", MODES)
    _positive_number("BOOKS_POOL_SIZE", "10", integer=True)
    for name, default in (("BOOKS_POOL_TIMEOUT", "30"), ("BOOKS_ACCESS_TTL", "900"), ("BOOKS_SESSION_TTL", str(8 * 3600))):
        _positive_number(name, default)
    statement_timeout_from_env()   # 16단계
    hash_concurrency_from_env()    # 16단계
    load_shed.max_inflight_from_env()
    load_shed.retry_after_from_env()


@dataclass(frozen=True)
class PaymentSettings:
    """10단계 환경 변수를 읽고 검사한 값. None 인 시간 제한은 "끝없이 기다림"(실험용 off)이다."""
    url: str
    connect: float | None
    read: float | None
    write: float | None
    pool: float | None
    deadline: float          # math.inf 면 마감 없음
    strategy: str
    max_attempts: int
    send_keys: bool
    breaker: tuple[int, float] | None
    call_in_transaction: bool
    reconcile_min_age: float
    idempotency_ttl: float


def _seconds_or_off(name: str, default: str) -> float | None:
    raw = os.environ.get(name, default)
    if raw == "off":
        return None
    try:
        value = float(raw)
    except ValueError:
        raise RuntimeError(f"{name} 는 0보다 큰 초 또는 off 여야 한다(지금 {raw!r})") from None
    if not math.isfinite(value) or value <= 0 or value > 3600:
        raise RuntimeError(f"{name} 는 0보다 크고 3600 이하인 초 또는 off 여야 한다(지금 {raw!r})")
    return value


MAX_RECONCILE_MIN_AGE = 30 * 86400.0  # 대조 작업 최소 나이의 상한(초)
MAX_IDEMPOTENCY_TTL = 30 * 86400  # 30일. 이보다 길게 키를 들고 있을 이유가 없고, DB 의 시간 계산(make_interval)이 넘치지 않는 범위다


LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
CORS_EXPOSE_HEADERS = ["X-Request-ID", "ETag", "Last-Modified", "Link", "Location", "Retry-After", "RateLimit", "RateLimit-Policy",
                       "Deprecation", "Sunset", "Idempotent-Replayed", versions.HEADER, read_routing.WRITE_LSN_HEADER]


def _check_payment_url(url: str) -> None:
    """주소 모양뿐 아니라 호스트와 포트까지 서버를 켤 때 확인한다. 예전에는 http://127.0.0.1:nope 가 통과해,
    첫 요청에서 결제 서비스 클라이언트를 만들다 500 이 났다(10단계 교차검토).
    오류 문장에는 환경 변수 이름과 거절 이유만 넣고 받은 주소는 넣지 않는다. 주소에 계정과 비밀번호(user:pw@)가 들어 있으면
    서버 시작 실패 로그에 그대로 남았다(13단계 2회차 교차검토)."""
    bad = RuntimeError("BOOKS_PAYMENT_URL 은 http:// 또는 https:// 로 시작하고 ASCII 호스트(와 1–65535 의 포트)가 있으며 "
                       "쿼리(?)와 조각(#)이 없는 주소여야 한다(받은 값은 비밀 값이 섞였을 수 있어 적지 않는다)")
    # ASCII 만 받는다. 비 ASCII 호스트(예: http://☃.invalid)는 예전에 여기를 통과하고 httpx 클라이언트를 만들 때 InvalidURL(500)이 났다.
    # 쿼리가 붙은 기본 주소는 /v1/charges 가 쿼리 값 뒤에 붙는다(2회차 교차검토)
    if not url.isascii() or not re.fullmatch(r"https?://[^\s/?#]+(/[^\s?#]*)?", url):
        raise bad
    try:
        parts = urlsplit(url)
        port = parts.port  # 숫자가 아니거나 범위 밖이면 ValueError
        httpx.URL(url)     # httpx 가 받지 않는 주소도 여기서 걸러 낸다(클라이언트를 만드는 곳과 같은 해석)
    except (ValueError, httpx.InvalidURL):
        raise bad from None
    if parts.username is not None or parts.password is not None:
        raise RuntimeError("BOOKS_PAYMENT_URL 에 계정이나 비밀번호(user:pw@)를 넣지 않는다. 결제 서비스 인증 값은 주소가 아닌 곳으로 받는다"
                           "(받은 값은 적지 않는다)")
    if not parts.hostname or port == 0:
        raise bad
    # 13단계(OWASP API10:2023 "외부 API 와는 암호화된 통로로만"): 이 컴퓨터 밖의 결제 서비스는 https 만 받는다.
    # http 로 보내면 결제 요청(금액, 멱등 키)과 응답을 중간에서 읽거나 바꿀 수 있다
    if parts.scheme == "http" and parts.hostname not in LOOPBACK_HOSTS:
        raise RuntimeError(f"BOOKS_PAYMENT_URL 이 이 컴퓨터 밖을 가리키면 https 여야 한다. "
                           f"http 는 {', '.join(sorted(LOOPBACK_HOSTS))} 만 받는다(받은 값은 적지 않는다)")


def payment_settings_from_env() -> PaymentSettings:
    """10단계 환경 변수를 읽는다. 값이 틀리면(빈 문자열, 0, 음수, nan 포함) RuntimeError. 서버를 켤 때(lifespan) 불러 시작을 멈춘다."""
    url = os.environ.get("BOOKS_PAYMENT_URL", "http://127.0.0.1:8180")
    _check_payment_url(url)
    timeouts = [_seconds_or_off(f"BOOKS_PAYMENT_{kind}_TIMEOUT", default)
                for kind, default in (("CONNECT", "1"), ("READ", "2"), ("WRITE", "2"), ("POOL", "1"))]
    deadline = _seconds_or_off("BOOKS_PAYMENT_DEADLINE", "5")
    raw_retry = os.environ.get("BOOKS_PAYMENT_RETRY", "full_jitter:3")
    m = re.fullmatch(r"([a-z_]+):(\d{1,2})", raw_retry)
    if m is None or m.group(1) not in STRATEGIES or not 1 <= int(m.group(2)) <= 10:
        raise RuntimeError(f"BOOKS_PAYMENT_RETRY 는 '방식:최대 시도 수'(방식: {', '.join(STRATEGIES)}, 시도 수 1–10)여야 한다"
                           f"(지금 {raw_retry!r})")
    raw_breaker = os.environ.get("BOOKS_PAYMENT_BREAKER", "5/10")
    breaker = None
    if raw_breaker != "off":
        b = re.fullmatch(r"(\d{1,3})/(\d{1,4}(?:\.\d+)?)", raw_breaker)
        if b is None or int(b.group(1)) < 1 or float(b.group(2)) <= 0:
            raise RuntimeError(f"BOOKS_PAYMENT_BREAKER 는 '연속 실패 수/쉬는 초'(예: 5/10) 또는 off 여야 한다(지금 {raw_breaker!r})")
        breaker = (int(b.group(1)), float(b.group(2)))
    min_age = _positive_number("BOOKS_RECONCILE_MIN_AGE", "30")
    if min_age > MAX_RECONCILE_MIN_AGE:  # 아주 큰 값은 DB 의 시각 계산(make_interval) 범위를 넘어 대조 작업이 500 이 된다
        raise RuntimeError(f"BOOKS_RECONCILE_MIN_AGE({min_age})는 {MAX_RECONCILE_MIN_AGE:.0f}초(30일) 이하여야 한다")
    if deadline is not None and min_age <= deadline:
        raise RuntimeError(f"BOOKS_RECONCILE_MIN_AGE({min_age})는 BOOKS_PAYMENT_DEADLINE({deadline})보다 커야 한다. "
                           "같거나 작으면 아직 진행 중인 결제를 대조 작업이 '도착하지 않음'으로 볼 수 있다")
    call_in_tx = _choice("BOOKS_PAYMENT_CALL_IN_TX", "0", ("0", "1")) == "1"
    if call_in_tx and os.environ.get("BOOKS_DEBUG_ROUTES") != "1":
        raise RuntimeError("BOOKS_PAYMENT_CALL_IN_TX=1 은 잠금 비교 실험 전용이다. 결제 서비스가 결제한 뒤 트랜잭션이 롤백되면 "
                           "결제가 두 번 될 수 있다. 실습용 주소(BOOKS_DEBUG_ROUTES=1)를 켰을 때만 쓸 수 있다")
    ttl = _positive_number("BOOKS_IDEMPOTENCY_TTL", "86400")
    if ttl > MAX_IDEMPOTENCY_TTL:
        raise RuntimeError(f"BOOKS_IDEMPOTENCY_TTL 은 {MAX_IDEMPOTENCY_TTL}초(30일) 이하여야 한다(지금 {ttl})")
    return PaymentSettings(url, *timeouts, math.inf if deadline is None else deadline, m.group(1), int(m.group(2)),
                           _choice("BOOKS_PAYMENT_GATEWAY_KEYS", "1", ("0", "1")) == "1", breaker, call_in_tx, min_age, ttl)


def build_payment_service(settings: PaymentSettings, repo, hide_foreign: bool) -> PaymentService:
    """결제 서비스 호출(인프라)과 정책(재시도, 회로 차단기)을 골라 응용 서비스를 만든다. 고르는 곳은 이 함수 하나다."""
    from .payment_gateway import HttpPaymentGateway
    gateway = HttpPaymentGateway(settings.url, settings.connect, settings.read, settings.write, settings.pool)
    retry = RetryPolicy(settings.strategy, settings.max_attempts, retry_ambiguous=settings.send_keys)
    breaker = CircuitBreaker(*settings.breaker) if settings.breaker else None
    return PaymentService(repo, gateway, retry, breaker, deadline=settings.deadline, send_keys=settings.send_keys,
                          hide_foreign=hide_foreign, call_in_transaction=settings.call_in_transaction)


@dataclass(frozen=True)
class NotifySettings:
    """14단계: 알림 메일 설정."""
    mode: str
    smtp_host: str
    smtp_port: int
    smtp_timeout: float
    max_attempts: int
    lease: float
    backoff_base: float
    backoff_cap: float
    tz_name: str
    env: str
    republish_after: float


def _default_env() -> str:
    # DB 주소에서 DB 이름만 꺼낸다(주소에는 비밀번호가 들어 있으므로 주소 자체는 쓰지 않는다)
    from urllib.parse import urlsplit
    from .pg_repo import database_url
    return urlsplit(database_url()).path.lstrip("/").lower() or notifications_domain.DEFAULT_ENV


def notify_settings_from_env() -> NotifySettings:
    mode = _choice("BOOKS_NOTIFY_MODE", "queue", NOTIFY_MODES)
    host = os.environ.get("BOOKS_SMTP_HOST", "127.0.0.1")
    if host not in ("127.0.0.1", "::1", "localhost"):
        raise RuntimeError("BOOKS_SMTP_HOST 는 이 컴퓨터(127.0.0.1, ::1, localhost)만 받는다. 이 실습은 실제 메일을 보내지 않는다")
    port = int(_positive_number("BOOKS_SMTP_PORT", "8280", integer=True))
    if port > 65535:
        raise RuntimeError("BOOKS_SMTP_PORT 는 1–65535 여야 한다")
    attempts = int(_positive_number("BOOKS_JOB_MAX_ATTEMPTS", "5", integer=True))
    if attempts > 20:
        raise RuntimeError("BOOKS_JOB_MAX_ATTEMPTS 는 1–20 이어야 한다")
    tz_name = os.environ.get("BOOKS_NOTIFY_TZ", notifications_domain.DEFAULT_TZ)
    try:
        notifications_domain.zone(tz_name)
    except (ValueError, KeyError, OSError) as e:
        raise RuntimeError(f"BOOKS_NOTIFY_TZ 는 시간대 이름(예: Asia/Seoul)이어야 한다(지금 {tz_name!r})") from e
    env = os.environ.get("BOOKS_NOTIFY_ENV") or _default_env()
    try:
        notifications_domain.check_env(env)
    except ValueError as e:
        raise RuntimeError(f"BOOKS_NOTIFY_ENV 는 소문자·숫자·_·- 로 1–40자여야 한다(지금 {env!r})") from e
    cap = _positive_number("BOOKS_JOB_BACKOFF_CAP", "60")
    republish = _positive_number("BOOKS_JOB_REPUBLISH_AFTER", "300")
    if republish <= cap:
        raise RuntimeError("BOOKS_JOB_REPUBLISH_AFTER 는 BOOKS_JOB_BACKOFF_CAP 보다 커야 한다(다시 시도를 기다리는 작업을 잃은 것으로 보지 않게)")
    return NotifySettings(mode, host, port, _positive_number("BOOKS_SMTP_TIMEOUT", "5"), attempts,
                          _positive_number("BOOKS_JOB_LEASE", "30"), _positive_number("BOOKS_JOB_BACKOFF_BASE", "1"),
                          cap, tz_name, env, republish)


def build_notification_service(settings: NotifySettings, repo, hide_foreign: bool) -> NotificationService:
    from .smtp_mailer import SmtpMailer
    return NotificationService(repo, SmtpMailer(settings.smtp_host, settings.smtp_port, settings.smtp_timeout),
                               hide_foreign=hide_foreign, max_attempts=settings.max_attempts, lease_seconds=settings.lease,
                               backoff_base=settings.backoff_base, backoff_cap=settings.backoff_cap, mode=settings.mode,
                               env=settings.env, tz=notifications_domain.zone(settings.tz_name),
                               republish_after=settings.republish_after)


@dataclass(frozen=True)
class CacheConfig:
    kind: str                      # off / memory / redis / tiered
    settings: object | None = None  # book_cache.CacheSettings
    redis_url: str | None = None
    redis_timeout: float | None = 0.05
    breaker: tuple[int, float] | None = (5, 10.0)
    env: str = ""
    local_ttl: float = 2.0
    local_items: int = 10_000


CACHE_KINDS = ("off", "memory", "redis", "tiered")
DEFAULT_REDIS_URL = "redis://api:api@127.0.0.1:6390/0"   # api-lab 의 실습용 Redis(docker-compose.yml 의 cache 묶음)


def _fraction(name: str, default: str, low: float, high: float) -> float:
    raw = os.environ.get(name, default)
    try:
        value = float(raw)
    except ValueError:
        raise RuntimeError(f"{name} 는 숫자여야 한다(지금 {raw!r})") from None
    if not (math.isfinite(value) and low <= value <= high):
        raise RuntimeError(f"{name} 는 {low}–{high} 여야 한다(지금 {raw!r})")
    return value


def cache_settings_from_env() -> CacheConfig:
    """18단계 환경 변수. 값이 틀리면 RuntimeError(서버를 켤 때 멈춘다)."""
    from .book_cache import PROTECTIONS, CacheSettings
    from .cache_policy import Ttl
    _choice("BOOKS_READ_LOCK", "0", ("0", "1"))
    kind = _choice("BOOKS_BOOK_CACHE", "off", CACHE_KINDS)
    if kind == "off":
        return CacheConfig("off")
    fresh = _positive_number("BOOKS_BOOK_CACHE_TTL", "60")
    if fresh > 86400:
        raise RuntimeError("BOOKS_BOOK_CACHE_TTL 은 86400초(하루) 이하여야 한다")
    jitter = _fraction("BOOKS_BOOK_CACHE_JITTER", "0.1", 0.0, 0.5)
    stale = _fraction("BOOKS_BOOK_CACHE_STALE", "0", 0.0, 86400.0)
    protect = _choice("BOOKS_BOOK_CACHE_PROTECT", "lock", PROTECTIONS)
    try:
        settings = CacheSettings(Ttl(fresh, jitter, stale), protect=protect)
    except ValueError as e:
        raise RuntimeError(f"캐시 설정이 맞지 않다: {e} (BOOKS_BOOK_CACHE_PROTECT=swr 이면 BOOKS_BOOK_CACHE_STALE 이 0 보다 커야 한다)") from None
    local_ttl = _positive_number("BOOKS_BOOK_CACHE_LOCAL_TTL", "2")
    local_items = int(_positive_number("BOOKS_BOOK_CACHE_LOCAL_ITEMS", "10000", integer=True))
    if kind == "memory":
        return CacheConfig(kind, settings, local_items=local_items)
    url = env_secrets.read("BOOKS_REDIS_URL")
    if url is None:
        url = DEFAULT_REDIS_URL
    from .cache_redis import check_url
    try:
        check_url(url)   # 빈 값도 여기서 걸린다(실습용 주소로 몰래 바꾸지 않는다)
    except ValueError as e:
        raise RuntimeError(f"BOOKS_REDIS_URL 이 맞지 않다: {e}") from None
    raw_timeout = os.environ.get("BOOKS_REDIS_TIMEOUT", "50")
    timeout = None
    if raw_timeout != "off":
        if not re.fullmatch(r"[1-9][0-9]{0,4}", raw_timeout):
            raise RuntimeError(f"BOOKS_REDIS_TIMEOUT 은 1–99999 의 정수(밀리초) 또는 off 여야 한다(지금 {raw_timeout!r})")
        timeout = int(raw_timeout) / 1000
    raw_breaker = os.environ.get("BOOKS_REDIS_BREAKER", "5/10")
    breaker = None
    if raw_breaker != "off":
        b = re.fullmatch(r"(\d{1,3})/(\d{1,4}(?:\.\d+)?)", raw_breaker)
        if b is None or int(b.group(1)) < 1 or float(b.group(2)) <= 0:
            raise RuntimeError(f"BOOKS_REDIS_BREAKER 는 '연속 실패 수/쉬는 초'(예: 5/10) 또는 off 여야 한다(지금 {raw_breaker!r})")
        breaker = (int(b.group(1)), float(b.group(2)))
    env = os.environ.get("BOOKS_CACHE_ENV") or _default_env()
    if not re.fullmatch(r"[a-z0-9_-]{1,40}", env):
        raise RuntimeError(f"BOOKS_CACHE_ENV 는 소문자·숫자·_·- 로 1–40자여야 한다(지금 {env!r})")
    return CacheConfig(kind, settings, url, timeout, breaker, env, local_ttl, local_items)


def build_book_cache(cfg: CacheConfig):
    """18단계: 캐시 저장소를 골라 응용 계층의 BookCache 에 끼운다. off 면 None."""
    if cfg.kind == "off":
        return None
    from .book_cache import BookCache
    from .cache_memory import MemoryCacheStore
    if cfg.kind == "memory":
        return BookCache(MemoryCacheStore(cfg.local_items), cfg.settings)
    from .cache_redis import RedisCacheStore
    from .resilience import CircuitBreaker
    breaker = None if cfg.breaker is None else CircuitBreaker(threshold=cfg.breaker[0], reset_after=cfg.breaker[1])
    remote = RedisCacheStore(cfg.redis_url, cfg.env, timeout=cfg.redis_timeout, breaker=breaker)
    if cfg.kind == "redis":
        return BookCache(remote, cfg.settings)
    from .cache_tiered import TieredCacheStore
    return BookCache(TieredCacheStore(MemoryCacheStore(cfg.local_items), remote, local_ttl=cfg.local_ttl,
                                      floor_ttl=cfg.settings.tombstone_ttl), cfg.settings)


@dataclass(frozen=True)
class ReadSettings:
    """19단계 환경 변수를 읽고 검사한 값."""
    replicas: dict[str, str]          # 쓸 복제본 이름 → 주소(앞에서부터 BOOKS_READ_REPLICAS 개)
    max_lag_ms: float
    ryw: str
    sticky_window: float
    sync_commit: str | None
    pool_size: int
    poll: float
    breaker: tuple[int, float]


def parse_replica_urls(raw: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in raw.split():
        name, sep, url = item.partition("=")
        if not sep or not re.fullmatch(r"[a-z][a-z0-9_]{0,30}", name) or not url.startswith(("postgresql://", "postgres://")):
            raise RuntimeError("BOOKS_REPLICA_URLS 의 항목은 '이름=postgresql://…' 꼴이어야 한다(이름은 영어 소문자, 숫자, _)")
        if name in out or name == read_routing.PRIMARY:
            raise RuntimeError(f"BOOKS_REPLICA_URLS 의 이름이 겹치거나 쓸 수 없는 이름이다: {name}")
        out[name] = url
    return out


def read_settings_from_env() -> ReadSettings:
    raw_n = os.environ.get("BOOKS_READ_REPLICAS", "0")
    if not re.fullmatch(r"\d{1,2}", raw_n):
        raise RuntimeError(f"BOOKS_READ_REPLICAS 는 0 이상의 정수여야 한다(지금 {raw_n!r})")
    n = int(raw_n)
    urls = parse_replica_urls(env_secrets.read("BOOKS_REPLICA_URLS", "") or "") if n > 0 else {}
    if n > len(urls):
        raise RuntimeError(f"BOOKS_READ_REPLICAS={n} 인데 BOOKS_REPLICA_URLS 에는 {len(urls)}개뿐이다")
    sync = os.environ.get("BOOKS_SYNC_COMMIT")
    if sync is not None:
        from .pg_repo import SYNC_COMMITS
        _choice("BOOKS_SYNC_COMMIT", sync, SYNC_COMMITS)
    raw_breaker = os.environ.get("BOOKS_REPLICA_BREAKER", "3/5")
    m = re.fullmatch(r"(\d{1,3})/(\d{1,4}(?:\.\d+)?)", raw_breaker)
    if m is None or int(m.group(1)) < 1 or float(m.group(2)) <= 0:
        raise RuntimeError(f"BOOKS_REPLICA_BREAKER 는 '연속 실패 수/쉬는 초' 꼴이어야 한다(지금 {raw_breaker!r})")
    return ReadSettings(replicas=dict(list(urls.items())[:n]),
                        max_lag_ms=_positive_number("BOOKS_REPLICA_MAX_LAG_MS", "1000"),
                        ryw=_choice("BOOKS_READ_YOUR_WRITES", "off", read_routing.RYW_MODES),
                        sticky_window=_positive_number("BOOKS_STICKY_WINDOW", "5"),
                        sync_commit=sync,
                        pool_size=int(_positive_number("BOOKS_REPLICA_POOL_SIZE", os.environ.get("BOOKS_POOL_SIZE", "10"),
                                                       integer=True)),
                        poll=_positive_number("BOOKS_REPLICA_POLL", "0.2"),
                        breaker=(int(m.group(1)), float(m.group(2))))


def build_replicas(cfg: ReadSettings):
    """19단계: 복제본이 있으면 ReplicaSet(인프라)을 만든다. 없으면 None."""
    if not cfg.replicas:
        return None
    from .replicas import ReplicaSet
    return ReplicaSet(cfg.replicas, pool_size=cfg.pool_size, max_lag_ms=cfg.max_lag_ms, ryw=cfg.ryw, poll_interval=cfg.poll,
                      breaker=cfg.breaker)


def build_services_from_env() -> Services:
    server_settings_from_env()
    store = os.environ.get("BOOKS_STORE", "pg")
    if store == "memory":
        from .memory_repo import MemoryRepository
        repo = MemoryRepository()
    else:
        from .pg_repo import PgRepository
        reads = read_settings_from_env()
        repo = PgRepository(lock_mode=os.environ.get("BOOKS_LOCK_MODE", "for_update"),
                            pool_size=int(os.environ.get("BOOKS_POOL_SIZE", "10")),
                            pool_timeout=float(os.environ.get("BOOKS_POOL_TIMEOUT", "30")),
                            statement_timeout_ms=statement_timeout_from_env(),
                            read_lock=os.environ.get("BOOKS_READ_LOCK", "0") == "1",
                            replicas=build_replicas(reads), sync_commit=reads.sync_commit)
        try:
            repo.require_payment_schema()  # 서버를 켤 때 확인했어도, with 없이 만든 시험 도구는 여기서 처음 확인한다
        except Exception:
            repo.close()
            raise
    hasher = Argon2Hasher()
    limit = hash_concurrency_from_env()
    if limit is not None:
        hasher = LimitedHasher(hasher, limit)
    secret = env_secrets.read("BOOKS_JWT_SECRET") or secrets.token_urlsafe(48)
    csrf = env_secrets.read("BOOKS_CSRF_SECRET")
    auth = AuthService(repo, hasher, mode=os.environ.get("BOOKS_AUTH_MODE", "session"), codec=JwtCodec(secret),
                       access_ttl=float(os.environ.get("BOOKS_ACCESS_TTL", "900")),
                       session_ttl=float(os.environ.get("BOOKS_SESSION_TTL", str(8 * 3600))),
                       csrf_key=csrf.encode() if csrf else None)
    cursor_key = cursor_key_from_env()
    hide_foreign = os.environ.get("BOOKS_HIDE_FOREIGN", "1") != "0"
    notify = notify_settings_from_env()
    book_cache = build_book_cache(cache_settings_from_env())
    # 22단계: 캐시 무효화 아웃박스. 캐시를 켰을 때만 뜻이 있다
    cache_outbox = book_cache is not None and os.environ.get("BOOKS_CACHE_OUTBOX", "0") == "1"
    library = LibraryService(repo, hide_foreign=hide_foreign, cursors=HmacCursorCodec(cursor_key),
                             outbox=notify.mode == "queue", job_max_attempts=notify.max_attempts,
                             book_cache=book_cache, cache_outbox=cache_outbox)
    if cache_outbox:
        from .cache_outbox import CacheOutboxRelay
        library.cache_relay = CacheOutboxRelay(repo, book_cache,
                                               interval=float(os.environ.get("BOOKS_CACHE_OUTBOX_INTERVAL", "0.2")))
        library.cache_relay.start()
    pay = payment_settings_from_env()
    return Services(library, auth, hasher, env_secrets.read("BOOKS_SEED_PASSWORD"),
                    debug_routes=os.environ.get("BOOKS_DEBUG_ROUTES") == "1",
                    http=build_http_policy(http_settings_from_env()),
                    payments=build_payment_service(pay, repo, hide_foreign),
                    reconcile_min_age=pay.reconcile_min_age, idempotency_ttl=pay.idempotency_ttl,
                    notifications=build_notification_service(notify, repo, hide_foreign))


_services: Services | None = None
_build_lock = threading.Lock()


def pool_stats() -> dict | None:
    """16단계: 이미 만든 구성의 DB 연결 묶음 숫자. 구성을 새로 만들지 않는다(지표 주소가 DB 에 기대지 않게)."""
    repo = getattr(getattr(_services, "library", None), "repo", None)
    pool = getattr(repo, "pool", None)
    if pool is None:
        return None
    # get_stats() 는 requests_num 등 누적 값을 0 으로 되돌리지 않는다(pop_stats 는 되돌린다). 지표는 누적이어야 하므로 get_stats
    return pool.get_stats()


def replicas_of():
    """19단계: 이미 만든 구성의 복제본 묶음(없으면 None). 구성을 새로 만들지 않는다."""
    return getattr(getattr(getattr(_services, "library", None), "repo", None), "replicas", None)


def cache_of():
    """18단계: 이미 만든 구성의 책 캐시(없으면 None). 구성을 새로 만들지 않는다."""
    return getattr(getattr(_services, "library", None), "book_cache", None)


def get_services() -> Services:
    """첫 요청 때 만든다. 모듈을 불러오기만 해서는 DB에 접속하지 않게 하려는 것이다."""
    global _services
    if _services is None:
        with _build_lock:
            if _services is None:
                _services = build_services_from_env()
    return _services


def set_services(services: Services | None) -> None:
    """시험에서 다른 구성을 끼워 넣을 때 쓴다."""
    global _services
    _services = services


def get_library() -> LibraryService:
    return get_services().library


def get_auth() -> AuthService:
    return get_services().auth


def get_http() -> HttpPolicy:
    return get_services().http


def get_notifications():
    """14단계: 알림 응용 서비스. 시험이 끼워 넣은 구성에 없으면 None(대여 확인 메일을 보내지 않고, 알림 주소는 500)."""
    return get_services().notifications


def get_payments() -> PaymentService:
    payments = get_services().payments
    if payments is None:
        raise RuntimeError("결제 서비스가 구성되지 않았다(Services.payments)")
    return payments


@asynccontextmanager
async def lifespan(app: FastAPI):
    """서버를 켤 때 설정을 확인하고, 끌 때 연결 묶음을 닫고 만들어 둔 구성도 비운다."""
    global _services
    cursor_key_from_env()  # 7단계: 커서 서명 키가 짧으면 여기서 멈춘다(서버가 뜨지 않는다)
    if _services is None:
        server_settings_from_env()  # 5–6단계 설정(저장소, 잠금, 연결 수, 토큰 시간)
        http_security.max_body_bytes_from_env()  # 13단계: 본문 상한, CORS 출처, 문서 공개 설정이 틀리면 여기서 멈춘다
        http_security.cors_origins_from_env()
        http_security.docs_mode_from_env()
        http_settings_from_env()  # 9단계: 캐시·요청 수 제한 설정이 틀려도 여기서 멈춘다(시험이 구성을 끼워 넣었으면 건너뛴다)
        payment_settings_from_env()  # 10단계: 결제 서비스 주소, 시간 제한, 재시도 설정
        notify_settings_from_env()   # 14단계: 알림 방식, 메일 서버(이 컴퓨터만), 작업 시도 수와 임대 시간
        cache_settings_from_env()    # 18단계: 캐시 종류, 수명, Redis 주소와 시간 제한
        read_settings_from_env()     # 19단계: 복제본 수와 주소, 지연 상한, 자기 쓰기 읽기 방식
        if os.environ.get("BOOKS_DEBUG_ROUTES") == "1":
            logging.getLogger("library.startup").warning(
                "실습용 주소(/_debug/reset 등)가 열려 있다(관리자 토큰으로 표를 비울 수 있다). 인터넷에 공개하는 서버에서는 BOOKS_DEBUG_ROUTES 를 지운다")
        check_storage_schema()  # 10단계: 표 구조가 오래됐으면(0008 인덱스 없음) 여기서 멈춘다
    try:
        yield
    finally:
        with _build_lock:
            # 18단계 2회차 교차검토 8번: 캐시를 먼저 닫는다(새 갱신을 받지 않고, 돌고 있는 갱신을 정한 시간까지 기다린 뒤 Redis 를 닫는다).
            # 그다음에 DB 연결 묶음을 닫는다. 거꾸로 하면 뒤에서 도는 갱신이 닫힌 DB 묶음을 쓴다
            cache = getattr(getattr(_services, "library", None), "book_cache", None)
            if cache is not None:
                cache.close()
            repo = getattr(getattr(_services, "library", None), "repo", None)
            if hasattr(repo, "close"):
                repo.close()
            policy = getattr(_services, "http", None)
            for limiter in (getattr(policy, "limiter", None), getattr(policy, "login_limiter", None)):
                store = getattr(limiter, "store", None)
                if hasattr(store, "close"):
                    store.close()
            gateway = getattr(getattr(_services, "payments", None), "gateway", None)
            if hasattr(gateway, "close"):
                gateway.close()
            _services = None


def _fixed(shape: int, label: str) -> Callable:
    """주소로 버전을 정하는 방식(path, none): 라우터마다 버전이 하나로 정해져 있다."""
    selected = versions.Selected(shape, label, "path" if label.startswith("v") or label == "legacy" else "fixed")

    def dep(request: Request) -> None:
        request.state.api = selected
    return dep


VersionHeader = Annotated[str | None, Header(alias=versions.HEADER, description="API 버전. 없으면 기본값")]


def _by_number(request: Request, api_version: VersionHeader = None) -> None:
    """header 방식: Api-Version: 1 또는 2. 없으면 1. 헤더를 인자로 받아 문서에 매개변수로 드러낸다."""
    request.state.api = versions.parse_number(api_version)


def _caller(request: Request) -> Principal | None:
    """날짜 방식에서 계정에 고정된 버전을 찾으려고, 토큰이 있으면 누구인지 확인한다. 토큰이 틀리면 로그인하지 않은 요청으로 본다.
    (로그인이 꼭 필요한 주소는 그 주소의 인증 단계가 401 로 막는다. 여기서는 버전만 고른다)"""
    auth = get_auth()
    header = request.headers.get("authorization")
    token = None
    if header is not None:
        scheme, _, value = header.partition(" ")
        token = value.strip() if scheme.lower() == "bearer" and len(value) <= MAX_TOKEN_LENGTH else None
    elif auth.mode == "session":
        token = request.cookies.get(SESSION_COOKIE)
        token = token if token is not None and len(token) <= MAX_TOKEN_LENGTH else None
    if not token:
        return None
    try:
        return auth.authenticate(token)
    except DomainError:
        return None


def _by_date(request: Request, api_version: VersionHeader = None) -> None:
    """date 방식: Api-Version: <출시 날짜>. 없으면 로그인한 회원은 계정에 고정된 날짜, 아니면 가장 오래된 날짜."""
    value = api_version
    if value is not None:
        request.state.api = versions.parse_date(value)
        return
    who = _caller(request)
    if who is None:
        request.state.api = versions.from_release(versions.OLDEST_RELEASE, "default")
    else:
        request.state.api = versions.from_release(get_library().pinned_api_version(who, versions.LATEST_RELEASE), "pinned")


def _replace_default_422(operation: dict) -> None:
    """FastAPI 는 매개변수가 있는 주소에 422(HTTPValidationError, application/json)를 저절로 적는다.
    이 서비스에서 주소 값(경로 매개변수)이 틀리면 404 이고, 나머지 검증 오류는 problem+json 이다. 그 차이를 문서에 맞춘다.
    - 경로 매개변수만 있는 주소: 422 가 나올 수 없으므로 지운다(헤더 매개변수는 버전 헤더라서 틀리면 400 이다)
    - 그 밖: problem+json 의 ValidationProblem 으로 바꾼다"""
    found = operation.get("responses", {}).get("422")
    if not found or "application/json" not in found.get("content", {}):
        return
    params = operation.get("parameters", [])
    if "requestBody" not in operation and all(p.get("in") in ("path", "header") for p in params):
        del operation["responses"]["422"]
    else:
        operation["responses"]["422"] = schemas.errors(422)[422]


def _add_server_errors(operation: dict) -> None:
    """모든 주소에서 날 수 있는 서버 쪽 오류를 적는다.
    - 500: 예상하지 못한 오류. 미들웨어 바깥에서 만들어져 헤더가 없다
    - 503: 모든 주소가 DB 를 쓰므로 DB 연결이 부족하면 어디서나 날 수 있다. 그 주소의 다른 오류 응답에 적힌 헤더(버전 헤더 등)도 함께 적는다"""
    responses = operation["responses"]
    responses.setdefault("500", schemas.errors(500)[500])
    if "503" in responses:
        return
    entry = schemas.errors(503)[503]
    others = [v for k, v in responses.items() if k.startswith("4")]
    if others:
        entry = {**entry, "headers": {**others[0].get("headers", {}), **entry["headers"]}}
    responses["503"] = entry


def _add_rate_limit_docs(operation: dict) -> None:
    """9단계: 모든 주소에 429 를 적고, 500 을 뺀 모든 응답에 RateLimit, RateLimit-Policy 를 적는다(가장 바깥 미들웨어가 붙인다).
    500 은 미들웨어 바깥에서 만들어져 이 헤더가 없다. 429 는 가장 바깥 미들웨어가 만들어 버전 헤더가 없다."""
    responses = operation["responses"]
    responses.setdefault("429", schemas.errors(429)[429])
    for code, entry in list(responses.items()):
        if code in ("500", "429"):
            continue
        responses[code] = {**entry, "headers": {**entry.get("headers", {}), **schemas.headers("RateLimit", "RateLimit-Policy")}}


def rate_key(request: Request, policy: HttpPolicy) -> str:
    """요청 수 제한의 열쇠. 토큰이 맞으면 회원 번호, 아니면 클라이언트 IP(limits_http.client_ip 의 규칙).
    토큰 값 자체를 열쇠로 쓰지 않는다. 그러면 틀린 토큰을 바꿔 가며 보내 제한을 피할 수 있다."""
    who = _caller(request)
    if who is not None:
        return f"member:{who.member_id}"
    peer = request.client.host if request.client else None
    # 같은 이름의 헤더가 여러 줄이면 받은 순서대로 쉼표로 이은 한 값이다(RFC 9110 5.3). 프록시가 줄을 새로 덧붙이는 경우
    # 첫 줄만 읽으면 프록시가 적은 값을 놓치고 클라이언트가 쓴 값을 믿게 된다. 길이 상한은 이은 값에 건다(client_ip)
    forwarded = ", ".join(request.headers.getlist("x-forwarded-for")) or None
    return "ip:" + limits_http.client_ip(peer, forwarded, policy.client_ip_mode, policy.trusted_proxies)


def _merge(existing: str | None, value: str) -> str:
    """RateLimit, RateLimit-Policy 는 목록 헤더다. 처리 함수가 이미 붙인 정책(로그인 제한)이 있으면 뒤에 잇는다."""
    return value if not existing else f"{existing}, {value}"


def check_storage_schema() -> None:
    """PostgreSQL 저장소이면 서버를 켤 때 표 구조를 확인한다. "연체료 하나에 결제 하나" 인덱스가 없으면 StorageNotReady 로
    시작을 멈춘다(그대로 뜨면 새 키로 다시 보낸 결제가 두 번 결제된다). DB에 접속하지 못하는 것은 앞 단계처럼 시작을 막지 않는다.
    DB가 나중에 뜨면 첫 요청에서 같은 확인을 하고, 그때 인덱스가 없으면 503 이다."""
    if os.environ.get("BOOKS_STORE", "pg") == "memory":
        return
    wait = _choice("BOOKS_STARTUP_SCHEMA", "stop", ("stop", "wait")) == "wait"
    import psycopg
    from .pg_repo import require_payment_schema_at
    try:
        require_payment_schema_at()
    except StorageNotReady as e:
        if not wait:
            raise
        # 15단계: 뜬 채로 준비되지 않음을 알린다. 업무 요청은 구성을 만들 때 같은 확인에 걸려 503 이므로 두 번 결제되지 않는다
        logging.getLogger("library.startup").error("표 구조가 맞지 않아 준비되지 않은 상태로 뜬다(BOOKS_STARTUP_SCHEMA=wait): %s", e)
    except psycopg.OperationalError as e:
        logging.getLogger("library.startup").warning("서버를 켤 때 DB에 접속하지 못해 표 구조를 확인하지 못했다: %s", e)


def storage_not_ready(exc: Exception) -> Response:
    """표 구조가 오래돼 처리할 수 없다. 운영자가 마이그레이션을 올리기 전에는 다시 보내도 같으므로 Retry-After 를 붙이지 않는다."""
    return problems.problem(503, f"서버의 DB 표 구조가 최신이 아니라 처리하지 못했습니다({exc})",
                            type_slug="storage-not-ready", title="DB 표 구조가 최신이 아닙니다")


# --- 16단계: DB 오류의 503. 요청 종류마다 "다시 보내도 되는가"가 다르다 ---
# 결제 등록은 트랜잭션 여러 개 사이에 외부 결제 서비스를 부른다. 결제가 된 뒤 마지막 기록에서 DB 오류가 나면 돈은 이미 나갔을 수 있다.
# 그래서 결제 등록의 DB 오류는 늘 "처리됐는지 모름"으로 답한다(같은 Idempotency-Key 로 다시 보내면 두 번 결제되지 않는다).
# 나머지 쓰기(대여, 반납 등)는 트랜잭션 하나라, 연결을 얻지 못했거나(db-busy) 문장이 취소됐으면(db-slow) 롤백되어 저장한 것이 없다.
# 연결이 끊겼으면(db-unavailable) 커밋 도중이었을 수 있어 어느 쓰기든 저장됐는지 모른다.
_PAYMENT_CREATE = re.compile(r"/payments/?$")
_RENTAL_CREATE = re.compile(r"/rentals/?$")
_RENTAL_ONE = re.compile(r"/rentals/\d+/?$")
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


def is_payment_create(method: str, path: str) -> bool:
    return method == "POST" and bool(_PAYMENT_CREATE.search(path))


def retry_hint(method: str, path: str) -> str:
    """처리됐는지 모르는 요청을 어떻게 다시 보낼지. 16 문서 "DB 오류 뒤 다시 보내기" 표와 같은 내용이다."""
    if method in SAFE_METHODS:
        return "읽기라 잠시 뒤 그대로 다시 보내도 됩니다"
    if is_payment_create(method, path):
        return ("결제가 이미 됐을 수 있습니다. 같은 Idempotency-Key 와 같은 본문으로 다시 보내세요. 이미 된 결제는 다시 하지 않고 "
                "결과를 돌려줍니다(아직 처리 중이면 409 이니 잠시 뒤 다시). 결제 번호를 알면 GET /payments/{id} 로 상태를 볼 수 있습니다")
    if method == "POST" and _RENTAL_CREATE.search(path):
        return ("대여가 이미 저장됐을 수 있습니다. 자동으로 다시 보내지 말고 GET /members/{id}/rentals 로 확인한 뒤 보내세요. "
                "그대로 다시 보내면 같은 책을 두 번 빌릴 수 있습니다")
    if method == "PATCH" and _RENTAL_ONE.search(path):
        return "같은 반납 요청은 다시 보내도 됩니다(이미 반납한 대여는 다시 바꾸지 않습니다)"
    return "쓰기는 저장됐는지 다시 읽어 확인한 뒤 보내세요"


def _unknown_payment(type_slug: str, title: str, cause: str) -> Response:
    return problems.problem(503, f"{cause}. {retry_hint('POST', '/payments')}", type_slug=type_slug, title=title,
                            outcome="unknown", headers={"Retry-After": "1"})


def db_busy(method: str = "GET", path: str = "") -> Response:
    # 16단계: 연결이 모두 쓰이는 중일 때만이 아니라 DB 에 닿지 않아 새 연결을 맺지 못할 때도 같은 시간 초과(PoolTimeout)가 난다
    title = "DB 연결을 얻지 못했습니다"
    if is_payment_create(method, path):
        return _unknown_payment("db-busy", title, "제한 시간 안에 DB 연결을 얻지 못했습니다")
    return problems.problem(503, "제한 시간 안에 DB 연결을 얻지 못해 처리하지 못했습니다(연결이 모두 쓰이는 중이거나 DB 에 닿지 않음). "
                            "저장한 것이 없으니 잠시 뒤 다시 보내세요",
                            type_slug="db-busy", title=title, outcome="not-processed", headers={"Retry-After": "1"})


# 연결 오류, 연결 없음, 연결 실패, 트랜잭션 결과 모름, DB 종료 세 가지. 연결 거절(08004)이나 프로토콜 위반(08P01)은 넣지 않는다.
# 08007(transaction resolution unknown)은 커밋 도중 연결을 잃은 경우라 "처리됐는지 모름" 503 이 정확히 맞는 답이다
LOST_SQLSTATES = ("08000", "08003", "08006", "08007", "57P01", "57P02", "57P03")


def connection_lost(exc: Exception) -> bool:
    """처리 중 DB 와의 연결이 끊긴 것이 확실한 오류인가. psycopg 의 OperationalError 에는 교착 상태(40P01), 직렬화 실패(40001),
    잠금 못 얻음(55P03), 연결 수 초과(53300)도 들어 있어 종류로만 고르면 안 된다. 끊김으로 보는 것은 둘이다.
    ① DB 가 보낸 오류 코드가 LOST_SQLSTATES 중 하나
    ② 오류 코드가 없지만 psycopg 가 그 연결을 깨졌다고 표시함(pg_repo.transaction 이 connection_broken 을 붙인다. 소켓이 끊긴 경우)
    오류 코드도 없고 연결도 멀쩡하면 끊김이라고 단정할 수 없어 놓친 예외(500)로 둔다."""
    if not isinstance(exc, OperationalError) or isinstance(exc, QueryCanceled):
        return False
    if type(exc).__module__.startswith("psycopg_pool"):
        return False   # 연결 묶음 자체의 오류(닫힘, 기다리는 요청 너무 많음)는 끊김이 아니다. PoolTimeout 은 db_busy 가 따로 받는다
    code = getattr(exc, "sqlstate", None)
    if code is not None:
        return code in LOST_SQLSTATES
    return getattr(exc, "connection_broken", False) is True


def db_unavailable(method: str = "GET", path: str = "", processed_nothing: bool = False) -> Response:
    """16단계: 요청을 처리하던 중 DB 와의 연결이 끊겼다(DB 재시작, 네트워크 끊김). 전에는 처리기가 없어 500 이었다(실험 8-2).
    끊긴 때가 커밋 도중이면 저장됐는지 서버도 모른다. 그래서 '처리하지 않았다'고 하지 않고 요청 종류별로 다시 보내는 법을 알린다.
    processed_nothing: 요청 수 제한 미들웨어처럼 업무 처리 전에 끊긴 경우."""
    title = "DB 와의 연결이 끊겼습니다"
    if processed_nothing:
        return problems.problem(503, "요청을 처리하기 전에 DB 와의 연결이 끊겼습니다. 저장한 것이 없으니 잠시 뒤 다시 보내세요",
                                type_slug="db-unavailable", title=title, outcome="not-processed", headers={"Retry-After": "1"})
    if is_payment_create(method, path):
        return _unknown_payment("db-unavailable", title, "처리하던 중 DB 와의 연결이 끊겼습니다")
    unknown = method not in SAFE_METHODS
    return problems.problem(503, f"처리하던 중 DB 와의 연결이 끊겼습니다. {retry_hint(method, path)}",
                            type_slug="db-unavailable", title=title, outcome="unknown" if unknown else "not-processed",
                            headers={"Retry-After": "1"})


def statement_timed_out(exc: Exception) -> bool:
    """57014(query_canceled)는 문장 시간 제한(statement_timeout)과 운영자의 취소(pg_cancel_backend 등)가 같은 코드다.
    둘을 가르는 것은 DB 가 보낸 문장뿐이다("canceling statement due to statement timeout" / "... due to user request").
    이 문장은 DB 의 lc_messages 설정에 따라 번역되므로, 영어가 아니면 모두 '그 밖의 취소'로 본다(16 문서에 적음)."""
    diag = getattr(exc, "diag", None)
    text = (getattr(diag, "message_primary", None) or str(exc) or "").lower()
    return "statement timeout" in text


def db_slow(method: str = "GET", path: str = "", timed_out: bool = True) -> Response:
    """16단계: DB 가 문장을 취소했다(57014). 트랜잭션은 롤백됐다. 다만 결제 등록은 그 앞 트랜잭션과 외부 결제가 이미 끝났을 수 있다.
    timed_out=False 는 문장 시간 제한이 아닌 취소(운영자의 취소 등)."""
    title = "DB 가 느립니다" if timed_out else "DB 가 문장을 취소했습니다"
    slug = "db-slow" if timed_out else "db-canceled"
    cause = ("DB 가 제한 시간 안에 답하지 못했습니다" if timed_out
             else "DB 쪽에서 문장을 취소했습니다(문장 시간 제한이 아닌 취소. 운영자의 취소 등)")
    if is_payment_create(method, path):
        return _unknown_payment(slug, title, cause)
    return problems.problem(503, f"{cause}. 롤백되어 저장한 것이 없으니 잠시 뒤 다시 보내세요", type_slug=slug, title=title,
                            outcome="not-processed", headers={"Retry-After": "1"})


def mount_versions(app: FastAPI, mode: str) -> None:
    """버전 방식에 따라 라우터를 붙인다. 규칙(응용·도메인)과 저장소는 모든 버전이 함께 쓴다. 다른 것은 응답 모양뿐이다."""
    deprecated = ("Deprecation", "Sunset", "Link")  # Link: 폐지 안내 링크(rel="deprecation")
    if mode == "path":
        # 버전 없는 주소는 6단계 클라이언트가 쓰던 주소다. 모양 1로 남기고 문서에서는 숨긴다(/v1 과 같다)
        app.include_router(build_router(get_library, get_auth, get_http, 1, _fixed(1, "legacy"), deprecated, get_payments=get_payments, get_notifications=get_notifications), include_in_schema=False)
        app.include_router(build_router(get_library, get_auth, get_http, 1, _fixed(1, "v1"), deprecated, get_payments=get_payments, get_notifications=get_notifications), prefix="/v1", tags=["v1"])
        app.include_router(build_router(get_library, get_auth, get_http, 2, _fixed(2, "v2"), get_payments=get_payments, get_notifications=get_notifications), prefix="/v2", tags=["v2"])
    elif mode == "header":
        app.include_router(build_router(get_library, get_auth, get_http, None, _by_number, (versions.HEADER, *deprecated), version_errors=True,
                                       get_payments=get_payments, get_notifications=get_notifications))
    elif mode == "date":
        app.include_router(build_router(get_library, get_auth, get_http, None, _by_date, (versions.HEADER, *deprecated), version_errors=True,
                                       get_payments=get_payments, get_notifications=get_notifications))
    elif mode == "none":
        app.include_router(build_router(get_library, get_auth, get_http, 2, _fixed(2, "none"), get_payments=get_payments, get_notifications=get_notifications))
    else:
        raise RuntimeError(f"BOOKS_VERSIONING 은 {', '.join(versions.MODES)} 중 하나여야 한다(지금 {mode!r})")


def create_app(mode: str = "path", trust_request_id: bool | None = None) -> FastAPI:
    """trust_request_id: 클라이언트가 보낸 X-Request-ID 를 그대로 쓸지. None 이면 환경 변수 BOOKS_TRUST_REQUEST_ID(1 이면 씀, 기본 0)."""
    if trust_request_id is None:
        trust_request_id = os.environ.get("BOOKS_TRUST_REQUEST_ID", "0") == "1"
    logging_setup.ensure_redaction()  # 12단계: 이 서비스의 로거 처리기에 가리는 필터가 없으면 붙인다(실행 설정을 빠뜨려도)
    docs = http_security.docs_mode_from_env()
    hidden = {"openapi_url": None, "docs_url": None, "redoc_url": None} if docs == "off" else {}
    app = FastAPI(title="도서 대여 서비스 (19단계: 읽기 복제본)", version=f"versioning={mode}", lifespan=lifespan, **hidden,
                  description=f"버전 방식: {mode}. 응답의 모르는 필드는 무시하고, 값 목록(등급 등)에 모르는 값이 와도 받아 주세요. "
                              "이 두 가지를 지키면 필드 추가와 값 추가는 버전을 올리지 않고 내보냅니다.")
    app.state.versioning = mode
    problems.install(app)
    mount_versions(app, mode)
    metrics = health.HttpMetrics(health.app_version())  # 15단계: 앱마다 지표 저장소를 따로 둔다
    app.state.metrics = metrics
    metrics.watch_pool(pool_stats)
    metrics.watch_replicas(replicas_of)   # 19단계: 읽기가 어디로 갔는지, 복제본 상태와 지연
    metrics.watch_cache(cache_of)   # 18단계: 캐시 사건 수(적중, 놓침, DB 읽기, 무효화). 캐시를 꺼 두었으면 내지 않는다  # 16단계: 연결 묶음의 크기, 기다린 요청 수(묶음을 만들기 전이면 내지 않는다)
    app.include_router(health.build_router(get_services, metrics))
    vary = {"header": [versions.HEADER], "date": [versions.HEADER, "Authorization", "Cookie"]}.get(mode, [])

    @app.middleware("http")
    async def version_headers(request: Request, call_next):
        """고른 버전을 응답에 알리고(헤더 방식, 날짜 방식), 폐지 예정 버전이면 Deprecation, Sunset, 안내 Link 를 붙이고, 사용량을 기록한다.
        Vary: 같은 주소라도 버전 헤더(날짜 방식은 계정도)에 따라 응답이 달라지므로, 캐시가 그 값까지 구분하게 한다(RFC 9110 12.5.5절)."""
        response = await call_next(request)
        if vary:
            response.headers["Vary"] = versions.add_vary(response.headers.get("Vary"), vary)
        selected = getattr(request.state, "api", None)
        if selected is not None:
            if mode in ("header", "date"):
                response.headers[versions.HEADER] = selected.label
            policy = versions.DEPRECATIONS.get(selected.shape) if mode != "none" else None
            if policy is not None:
                response.headers.update(policy.headers())
                # 304 의 헤더는 캐시가 저장한 응답의 같은 이름 헤더를 바꾼다(RFC 9111 4.3.4). 쪽 이동 Link 가 없는 304 에
                # 폐지 안내 Link 만 붙이면 저장한 쪽 이동 링크가 지워지므로, 그때는 Link 를 붙이지 않는다(저장한 Link 가 그대로 남는다)
                if response.status_code != 304 or "link" in response.headers:
                    response.headers["Link"] = versions.add_link(response.headers.get("Link"), policy.link())
            # 12단계: 값은 extra 로 넘긴다(JSON 로그에서 api_version 으로 바로 찾고 셀 수 있게)
            usage_log.info("API 버전 사용", extra={"api_version": selected.label, "how": selected.how, "method": request.method,
                                                "route": problems.route_template(request), "status": response.status_code})
        return response

    ryw = _choice("BOOKS_READ_YOUR_WRITES", "off", read_routing.RYW_MODES)
    sticky_window = _positive_number("BOOKS_STICKY_WINDOW", "5")

    @app.middleware("http")
    async def read_consistency(request: Request, call_next):
        """19단계: 자기 쓰기 읽기 보장. 요청의 쿠키나 헤더로 "어디까지 보여야 하는가"를 요청 문맥(read_context)에 넣고,
        이 요청이 주 DB 에 썼으면(저장소가 문맥에 적는다) 응답에 쿠키(sticky)나 Books-Write-LSN 헤더(lsn)를 붙인다.
        처리 함수는 스레드에서 돌지만, 문맥을 복사해 가도 같은 ReadHint 객체를 가리키므로 여기서 결과를 읽을 수 있다."""
        if ryw == "off":
            return await call_next(request)
        now = time.time()
        consistency = read_routing.Consistency(
            min_lsn=read_routing.parse_read_after(request.headers.getlist(read_routing.READ_AFTER_HEADER)) if ryw == "lsn" else None,
            # 쿠키는 lsn 방식에서도 읽는다: 토큰을 받아 오지 못한 쓰기에는 쿠키를 대신 준다(2회차 교차검토 1번)
            primary_until=read_routing.parse_sticky(request.cookies.get(read_routing.STICKY_COOKIE), now, sticky_window))
        hint = read_context.ReadHint(consistency)
        token = read_context.read_hint_var.set(hint)
        try:
            response = await call_next(request)
        finally:
            read_context.read_hint_var.reset(token)
        if hint.wrote and (ryw == "sticky" or hint.lsn_missing):
            response.set_cookie(read_routing.STICKY_COOKIE, read_routing.sticky_value(time.time(), sticky_window),
                                max_age=max(1, math.ceil(sticky_window)), path="/", httponly=True, secure=True, samesite="lax")
        if hint.write_lsn is not None and ryw == "lsn" and not hint.lsn_missing:
            response.headers[read_routing.WRITE_LSN_HEADER] = read_routing.format_lsn(hint.write_lsn)
        return response

    @app.middleware("http")
    async def no_store_private_responses(request: Request, call_next):
        """인증 정보(Authorization 헤더나 세션 쿠키)를 실은 요청의 응답과, 401·403 응답은 캐시에 저장하지 못하게 한다.

        쿠키로 인증한 요청에는 Authorization 헤더가 없어서, HTTP 캐시 규칙(RFC 9111 3.5절)의 "Authorization 이 있으면
        공유 캐시에 저장하지 않는다"가 적용되지 않는다. 그러면 중간 캐시가 한 회원의 응답(GET /me, 대여 기록)을 저장해
        다른 사람에게 줄 수 있다. 인증이 필요 없는 조회(책 목록 등)는 인증 정보 없이 오면 그대로 둔다.
        """
        response = await call_next(request)
        has_credentials = "authorization" in request.headers or SESSION_COOKIE in request.cookies
        if has_credentials or response.status_code in (401, 403):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.middleware("http")
    async def rate_limit(request: Request, call_next):
        """9단계에는 가장 바깥 미들웨어였다(13단계에는 본문 크기 제한 안쪽). 처리 함수, 인증, 요청 값 검사보다 먼저 한도를 확인한다.
        DB를 쓸 수 있는 일(구성 만들기, 토큰 확인, PostgreSQL 카운터)은 스레드에서 돌려 이벤트 루프를 막지 않는다."""
        # 15단계: 상태 확인과 지표 주소도 세지 않는다. 세면 살아 있음 확인이 DB(구성 만들기)에 기대고, 프록시의 잦은 확인이 한도를 쓴다
        if request.url.path.startswith("/_debug/") or request.url.path in health.PROBE_PATHS:
            return await call_next(request)
        try:
            services = await run_in_threadpool(get_services)
        except StorageNotReady as e:
            return storage_not_ready(e)  # 미들웨어의 예외는 예외 처리기까지 가지 않아 직접 만든다
        policy = services.http
        limiter = policy.limiter
        if limiter is None:
            return await call_next(request)
        try:
            key = await run_in_threadpool(rate_key, request, policy)
            decision = await run_in_threadpool(limiter.hit, key, policy.clock())
        except PoolTimeout:
            # 미들웨어에서 난 예외는 아래 예외 처리기(@app.exception_handler)까지 가지 않아 500 이 된다. 같은 503 을 직접 만든다.
            # 요청 수 세기는 업무 처리 전이라 결제 등록이라도 아직 아무것도 하지 않았다
            return db_busy()
        except QueryCanceled as e:
            return db_slow(timed_out=statement_timed_out(e))
        except OperationalError as e:
            if not connection_lost(e):
                raise
            return db_unavailable(processed_nothing=True)
        if not decision.allowed:
            return limits_http.too_many_requests("default", limiter, decision,
                                                 "요청이 너무 많습니다. Retry-After 초 뒤에 다시 보내세요")
        response = await call_next(request)
        for name, value in limits_http.rate_headers("default", limiter, decision).items():
            response.headers[name] = _merge(response.headers.get(name), value)
        return response

    # 13단계: CORS → 본문 크기 제한 순서로 등록한다(나중에 등록한 것이 바깥). 본문 크기 제한이 CORS 바깥이라, CORS 미들웨어가
    # 곧바로 답하는 사전 요청(OPTIONS)도 본문 크기 제한을 거친다. 처음에는 순서가 반대라 허용한 출처의 사전 요청에 65,537바이트를
    # 붙여도 413 이 아니라 200 이었다(13단계 2회차 교차검토). 413 응답에는 BodyLimit 이 허용한 출처의 CORS 헤더를 직접 붙인다.
    # 둘 다 요청 번호 미들웨어 안쪽이라 413 응답과 CORS 거절에도 요청 번호와 접근 로그가 붙는다.
    # 보안 헤더는 미들웨어가 아니라 앱 전체(Starlette 의 바깥 오류 처리기 포함)를 감싸는 ASGI 계층에서 붙인다(맨 아래)
    origins = http_security.cors_origins_from_env()
    if origins:
        app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=True,
                           allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
                           allow_headers=["Authorization", "Content-Type", "X-CSRF-Token", "Idempotency-Key", "If-Match",
                                          "If-None-Match", "If-Unmodified-Since", "If-Modified-Since", versions.HEADER,
                                          read_routing.READ_AFTER_HEADER],
                           expose_headers=CORS_EXPOSE_HEADERS, max_age=600)
    app.add_middleware(http_security.BodyLimit, max_bytes=http_security.max_body_bytes_from_env(), cors_origins=origins,
                       cors_expose=CORS_EXPOSE_HEADERS)
    # 16단계: 넘치는 요청 덜어 내기. 요청 번호·접근 로그 미들웨어 바로 안쪽이라, 덜어 낸 503 도 접근 로그와 지표에 남는다.
    # 요청 수 제한(DB 를 쓴다), 본문 크기 제한, 처리 함수보다 바깥이라 덜어 낼 요청에는 DB 도 스레드도 쓰지 않는다
    limit = load_shed.max_inflight_from_env()
    gate = load_shed.InflightGate(limit) if limit is not None else None
    app.state.inflight = gate
    metrics.watch_inflight(gate)
    app.add_middleware(load_shed.LoadShed, gate=gate, retry_after=load_shed.retry_after_from_env(), exempt=health.PROBE_PATHS,
                       cors_origins=origins, cors_expose=CORS_EXPOSE_HEADERS)

    @app.middleware("http")
    async def request_id_and_access_log(request: Request, call_next):
        """12단계: 가장 바깥 미들웨어(13단계의 보안 헤더는 미들웨어가 아니라 앱 전체를 감싸는 계층이라 그보다 바깥에 있다). 요청 추적 번호를 정하고, 접근 로그를 한 줄 남기고, 놓친 예외를 500 으로 바꾼다.

        - 번호: X-Request-ID 헤더가 형식에 맞으면 그 값, 아니면 새로 만든다(request_context.accept). 응답 헤더에 돌려준다
        - 접근 로그(library.access): 메서드, 주소 틀(/books/{book_id}. 실제 번호가 아니라 틀이라 같은 주소끼리 묶인다),
          상태 코드, 걸린 시간. 5xx 는 ERROR, 나머지는 INFO. 주소 뒤 ?쿼리, 헤더, 본문은 남기지 않는다(토큰, 개인 정보가 들어갈 수 있다)
        - 예외: 안쪽에서 처리하지 못한 예외는 Starlette 의 바깥 오류 처리기로 가면 이 미들웨어를 거치지 않아 번호 헤더와 접근 로그가
          빠진다. 그래서 여기서 잡아 problems.internal_error() 로 500 을 만든다(스택은 로그에만)."""
        values = request.headers.getlist(request_context.HEADER)
        request_id, replaced = request_context.accept(values, trust=trust_request_id)
        request.state.request_id = request_id  # 이 미들웨어 바깥의 오류 처리기가 번호를 되살릴 수 있게 scope 에도 둔다
        started = time.perf_counter()
        with request_context.bound(request_id):
            if replaced is not None:
                # 받은 값은 남기지 않는다(비밀 값, 줄바꿈, 아주 긴 값이 로그에 들어오지 않게). 이유, 길이, 해시 앞부분만 남긴다.
                # 믿지 않아서 버린 경우는 흔한 일이라 INFO, 믿는 설정인데 형식이 틀린 경우는 WARNING
                access_log.log(logging.INFO if replaced == "not_trusted" else logging.WARNING,
                               "받은 X-Request-ID 를 쓰지 않고 새로 만들었다",
                               extra={"reason": replaced, "received_length": sum(len(v) for v in values),
                                      "received_hash": request_context.fingerprint(values)})
            try:
                response = await call_next(request)
            except Exception as exc:
                response = problems.internal_error(request, exc)
            response.headers[request_context.HEADER] = request_id
            route = problems.route_template(request)
            status = response.status_code
            elapsed = time.perf_counter() - started
            metrics.observe(request.method, route, status, elapsed)  # 15단계: 접근 로그와 같은 값(주소 틀, 최종 상태 코드, 시간)
            access_log.log(logging.ERROR if status >= 500 else logging.INFO, "요청 처리",
                           extra={"method": request.method, "route": route, "status": status,
                                  "duration_ms": round(elapsed * 1000, 2)})
            return response

    def _debug_services(request: Request) -> Services:
        """실습용 주소를 쓸 수 있는지. 꺼져 있으면 누구에게나 404(주소가 없는 것처럼). 켜져 있어도 관리자만 쓴다.
        13단계 2회차 교차검토 전에는 켜면 로그인 없이 열려, BOOKS_DEBUG_ROUTES=1 하나로 누구나 PostgreSQL 의 회원, 대여, 결제,
        세션 표를 비울 수 있었다. 토큰은 Authorization 헤더로만 받는다(쿠키 로그인과 CSRF 확인은 이 주소에 두지 않았다)."""
        services = get_services()
        if not services.debug_routes:
            raise StarletteHTTPException(404)  # 주소가 없는 것처럼 답한다(problems.py 의 404 처리기를 탄다)
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token.strip() or len(token) > MAX_TOKEN_LENGTH:
            raise Unauthenticated("실습용 주소는 관리자 로그인이 필요합니다. Authorization: Bearer <토큰> 헤더를 붙여 보내세요")
        ensure_admin(services.auth.authenticate(token.strip()))
        return services

    @app.post("/_debug/reset", status_code=204, include_in_schema=False)
    def debug_reset(request: Request) -> Response:
        """실습용: 표를 비우고 예제 데이터를 넣는다. BOOKS_DEBUG_ROUTES=1 일 때만 연다.
        JWT 서명 키도 새로 만든다. 차단 목록이 비워져도 초기화 전에 로그아웃한 JWT 가 다시 통하지 않게 하려는 것이다."""
        services = _debug_services(request)
        services.library.repo.reset(services.seed_hashes())
        if services.library.book_cache is not None:
            services.library.book_cache.clear()   # 18단계: 책 번호를 1부터 다시 쓰므로 옛 번호의 캐시를 지운다
        services.auth.forget_issued_tokens()
        return Response(status_code=204)

    @app.get("/_debug/stats", include_in_schema=False)
    def debug_stats(request: Request) -> dict:
        """실습용: 지금 구성과, 서버가 시작된 뒤 저장소에 보낸 SQL 문장 수. BOOKS_DEBUG_ROUTES=1 일 때만 연다."""
        services = _debug_services(request)
        repo = services.library.repo
        return {"store": type(repo).__name__, "auth_mode": services.auth.mode, "versioning": mode,
                "hide_foreign": services.library.hide_foreign, "queries": getattr(repo, "query_count", None)}

    @app.post("/_debug/reconcile", include_in_schema=False)
    def debug_reconcile(request: Request, min_age: float | None = None) -> dict:
        """실습용: 대조 작업을 한 번 돌린다. min_age 를 주면 그 나이(초)보다 오래된 결제만 본다(없으면 설정값).
        BOOKS_DEBUG_ROUTES=1 일 때만 연다. 보관 시간이 지난 멱등 키도 지운다."""
        services = _debug_services(request)
        if min_age is not None and not (math.isfinite(min_age) and 0 <= min_age <= 86400):
            raise StarletteHTTPException(400, "min_age 는 0–86400 초여야 한다")
        report = services.payments.reconcile(services.reconcile_min_age if min_age is None else min_age)
        purged = services.payments.purge_keys(services.idempotency_ttl)
        return {"checked": report.checked, "succeeded": report.succeeded, "not_found": report.not_found,
                "mismatched": report.mismatched, "errors": report.errors, "review": report.review, "purged_keys": purged}

    @app.exception_handler(DomainError)
    async def domain_error(request: Request, exc: DomainError):
        return problems.business_problem(type(exc).__name__, exc.message, exc.info)

    @app.exception_handler(versions.UnsupportedVersion)
    async def unsupported_version(request: Request, exc: versions.UnsupportedVersion):
        return problems.problem(400, f"{versions.HEADER} 헤더 값 {exc.value!r} 은 받지 않는 버전입니다. supported 의 값 중 하나를 보내세요",
                                type_slug="unsupported-version", title="받지 않는 버전입니다", supported=exc.supported)

    @app.exception_handler(limits_http.RateLimited)
    async def rate_limited(request: Request, exc: limits_http.RateLimited):
        return limits_http.too_many_requests(exc.name, exc.limiter, exc.decision, exc.detail)

    @app.exception_handler(http_cache.ConditionTooLong)
    async def condition_too_long(request: Request, exc: http_cache.ConditionTooLong):
        return problems.problem(431, f"{exc}. 조건 헤더(If-Match, If-None-Match)를 줄여 다시 보내세요",
                                type_slug="header-too-large", title="요청 헤더가 너무 깁니다")

    @app.exception_handler(PoolTimeout)
    async def pool_timeout(request: Request, exc: PoolTimeout):
        return db_busy(request.method, request.url.path)

    @app.exception_handler(QueryCanceled)
    async def query_canceled(request: Request, exc: QueryCanceled):
        timed_out = statement_timed_out(exc)
        if not timed_out:
            logging.getLogger("library.db").warning("DB 가 문장을 취소했다(문장 시간 제한이 아님)", extra={"path": request.url.path})
        return db_slow(request.method, request.url.path, timed_out=timed_out)

    @app.exception_handler(OperationalError)
    async def db_connection_lost(request: Request, exc: OperationalError):
        # QueryCanceled 도 OperationalError 의 한 종류지만, 처리기는 가장 가까운 종류부터 찾으므로 위의 db_slow 가 먼저 쓰인다.
        # 끊김이 아닌 OperationalError(교착 상태 등)는 전처럼 놓친 예외로 둔다(가장 바깥 미들웨어가 500 으로 바꾼다)
        if not connection_lost(exc):
            raise exc
        return db_unavailable(request.method, request.url.path)

    @app.exception_handler(StorageNotReady)
    async def storage_not_ready_handler(request: Request, exc: StorageNotReady):
        return storage_not_ready(exc)  # 미들웨어를 거치지 않는 /_debug/ 주소

    def openapi() -> dict:
        """FastAPI 가 만든 문서에 오류 응답 모양(Problem, ValidationProblem)을 더한다. errors() 가 이 이름으로 가리킨다.
        FastAPI 기본 문서에 들어가는 HTTPValidationError(422 기본 모양)는 이 서비스가 쓰지 않으므로 뺀다."""
        if app.openapi_schema is None:
            doc = get_openapi(title=app.title, version=app.version, description=app.description, routes=app.routes)
            found = doc.setdefault("components", {}).setdefault("schemas", {})
            for unused in ("HTTPValidationError", "ValidationError"):
                found.pop(unused, None)
            found.update(schemas.component_schemas())
            for item in doc.get("paths", {}).values():
                for operation in item.values():
                    _replace_default_422(operation)
                    _add_server_errors(operation)
                    _add_rate_limit_docs(operation)
            app.openapi_schema = doc
        return app.openapi_schema

    app.openapi = openapi
    access.annotate(app)  # 13단계: 권한 표에 없는 주소가 있으면 여기서 멈춘다
    # 13단계: 보안 헤더는 앱 전체를 감싸는 가장 바깥 ASGI 계층에서 붙인다. 미들웨어(@app.middleware)로 두면 Starlette 가 그보다
    # 바깥에 두는 오류 처리기(ServerErrorMiddleware)가 만든 500 에는 붙지 않았다. 요청 번호 미들웨어 자체가 예외를 내는 경우가
    # 그렇다(13단계 2회차 교차검토). Starlette 는 첫 요청 때 build_middleware_stack() 으로 미들웨어 묶음을 만든다. 그 결과를 감싼다
    build_stack = app.build_middleware_stack
    app.build_middleware_stack = lambda: http_security.SecurityHeaders(build_stack())
    return app


app = create_app(os.environ.get("BOOKS_VERSIONING", "path"))
