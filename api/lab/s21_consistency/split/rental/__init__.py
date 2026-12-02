"""도서 대여 서비스. 대여 팀이 맡는다. 자기 DB(rental)의 books, rentals, payment_requests, outbox 표만 읽고 쓴다.

- domain.py           (도메인) 대여, 연체료를 낼 수 있는지, 결제 진행 표시
- ports.py            (도메인의 약속) 저장소, 결제 서비스 호출, 결과와 오류 종류
- service.py          (응용) 책 목록, 대여 만들기(+이벤트), 연체료 결제(동기), 결제 요청(비동기 202)과 그 처리
- payments_http.py    (인프라) 결제 서비스 HTTP 클라이언트. 시간 제한, 회로 차단기, 동시 호출 상한, 재시도 예산, 마감 넘기기
- payments_local.py   (인프라) 같은 프로세스 안에서 결제 서비스 코드를 바로 부른다(실험 1의 비교 대상)
- repo_memory.py, repo_pg.py, outbox_relay.py (인프라)
- app.py              (표현) 사용자 API. 게이트웨이 뒤에 둔다
"""
