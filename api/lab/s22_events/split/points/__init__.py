"""포인트 서비스(21단계). 포인트 팀이 맡는다. 자기 DB(points)의 ledger 표만 읽고 쓴다.

- domain.py      (도메인) 적립 규칙(대여료의 10%), 적립과 회수의 순서 규칙
- service.py     (응용) 적립, 회수, 잔액
- repo_memory.py, repo_pg.py (인프라)
- app.py         (표현) 내부 API. 대여 서비스(사가)만 부른다. 게이트웨이는 밖에 열지 않는다
"""
