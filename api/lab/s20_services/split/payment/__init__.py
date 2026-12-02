"""결제 서비스. 결제 팀이 맡는다. 자기 DB(payment)의 charges 표만 읽고 쓰고, 결제 대행사(실습에서는 fake_pg.py)를 부른다.

- domain.py   (도메인) 결제 상태, 금액 검사, 같은 멱등 키로 다시 온 요청의 판단
- ports.py    (도메인의 약속) 저장소와 결제 대행사 클라이언트가 지킬 약속
- service.py  (응용) 결제 한 건의 흐름: 마감 확인 → 멱등 키 자리 잡기 → 대행사 호출(재시도, 예산, 지터) → 결과 기록
- repo_memory.py, repo_pg.py, pg_client.py (인프라)
- app.py      (표현) 내부 API(/internal/v1/charges). 게이트웨이 밖으로 열지 않는다
"""
