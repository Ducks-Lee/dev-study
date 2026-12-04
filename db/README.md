# DB 학습

DBMS를 상황에 맞게 고르고, 그 이유를 설명할 수 있게 되는 것이 목표다. 최종 목표 수준은 실무 2–3년차 백엔드 개발자가 갖춘 DB 지식과 판단력이다.

> 설명의 근거는 두 가지다. 하나는 내부 구조이고, 다른 하나는 직접 해 본 실험 결과다.

## 학습 방법

1. [선택 기준 질문 목록](00-selection-questions.md)을 목차로 삼는다.
2. 질문에 답하는 내부 구조를 주제별로 학습한다.
3. 주제마다 실험 환경에서 직접 실험하고 수치를 기록한다.
4. 질문 목록의 "내 답"을 채운다.
5. 모든 주제를 마치면 나만의 선택 가이드를 쓴다.

## 정리하는 형식

"A를 골랐다"로 끝내지 않는다.

대신 이렇게 쓴다. "A를 고르면 무엇을 얻고 무엇을 포기하는가. 어떤 상황이면 B가 나은가."

결론마다 근거의 종류를 붙인다. 직접 측정한 것인지, 공식 문서에 있는 것인지, 가정한 상황인지 구분한다.

## 단순한 결론을 경계한다

아래 예처럼 "X면 무조건 Y" 식의 결론은 틀리기 쉽다. 선택 가이드를 쓸 때 다시 확인한다.

- 형태가 자유로운 데이터라고 꼭 문서형 DB가 필요한 것은 아니다. PostgreSQL도 `jsonb`와 재귀 쿼리로 상당 부분을 다룬다. (6단계에서 확인: jsonb에 인덱스를 만들면 MongoDB와 비슷한 조회 속도였다. 다만 6단계 거리 최단 경로는 그래프 DB가 약 100배 빨랐다.)
- 키 조회가 많다고 꼭 해시 인덱스가 나은 것은 아니다. B-tree 인덱스도 키 조회를 잘하고, 범위 조회까지 된다.
- 쓰기가 많다고 꼭 LSM-tree가 나은 것은 아니다. LSM-tree는 파일을 합치는 작업에 따로 비용이 든다.
- 서로 다른 행을 고치는 두 트랜잭션도 함께 지켜야 할 규칙을 깰 수 있다. 예: 당직자가 최소 한 명 있어야 하는데, 두 사람이 동시에 빠지는 경우.
- 거래 처리와 분석 중 하나만 골라야 하는 것은 아니다. 두 방식을 한 DB에서 함께 쓰는 제품도 있다.

## 진행 상황

| 순서 | 주제 | 상태 |
|---|---|---|
| 1 | [관계형 모델](01-relational-model.md) | 정리 완료 (실제 사례 미조사) |
| 2 | [인덱스와 실행 계획](02-index-and-query-plan.md) | 정리 완료 (실제 사례 미조사) |
| 3 | [트랜잭션](03-transaction-and-concurrency.md) | 정리 완료 (실제 사례 미조사) |
| 4 | [저장 구조](04-storage-engine.md) | 정리 완료 (실제 사례 미조사) |
| 5 | [로그와 복구](05-logging-and-recovery.md) | 정리 완료 (실제 사례 미조사) |
| 6 | [데이터 모델과 특화된 접근 방식](06-data-models.md) | 정리 완료 (실제 사례 미조사) |
| 7 | [행 저장과 열 저장](07-oltp-vs-olap.md) | 정리 완료 (실제 사례 미조사) |
| 8 | [복제와 고가용성](08-replication.md) | 정리 완료 (실제 사례 미조사) |
| 9 | [분산: 샤딩, CAP와 PACELC, 일관성 모델](09-distributed-db.md) | 정리 완료 (실제 사례 미조사) |
| 10 | [운영: 커넥션 풀, 모니터링, 스키마 변경, 업그레이드, 권한, 비용](10-operations.md) | 정리 완료 (실제 사례 미조사) |
| 마지막 | [나만의 DBMS 선택 가이드](99-selection-guide.md) | 정리 완료 |

"실제 사례 미조사"는 각 문서의 "실제 사례" 절에 검색어만 있고, 실제 장애나 운영 사례는 아직 찾지 않았다는 뜻이다. 사례 조사는 따로 진행한다.

## 실험 환경

실험은 Docker로 띄운 PostgreSQL 17에서 한다. 비교 실험에는 다른 DB 서버를 단계별 묶음으로 따로 띄운다(아래). 명령은 모두 `db/lab` 폴더에서 실행한다.

| 하려는 일 | 명령 |
|---|---|
| 시작 | `docker compose up -d` |
| 접속 | `docker compose exec postgres psql -U study -d study` |
| 종료 (데이터는 남김) | `docker compose down` |
| 초기화 (데이터까지 삭제) | `docker compose down -v` |

지금 환경으로 1–10단계의 실험을 모두 다시 돌릴 수 있다. 단계마다 추가한 서버는 아래와 같다.

- 1단계: 서버를 추가하지 않았다. 기존 `postgres` 서비스에 `s1_` 테이블을 만들어 실험하고, 끝나면 지운다. 실행은 `python py/01_relational.py`(전체, 2분 안팎)다.
- 4단계: SQLite와 RocksDB는 서버 없이 Python 패키지(`rocksdict`)로 돌렸다.
- 4단계 보강(실험 8): MySQL 8.4.13(`mysql-st`, 포트 3307)과 비교용 PostgreSQL 17(`pg-st`, 포트 5462)을 `storage` 묶음(profile)으로 추가했다. 평소에는 뜨지 않는다.
    - 두 서버 모두 메모리 1 GB, 데이터 캐시 128 MB, CPU 코어 2개로 묶었다. MySQL은 binlog를 껐다.
    - 서버 생성은 `python py/04_innodb_vs_pg.py setup`, 실험은 `python py/04_innodb_vs_pg.py range_scan`처럼 실험 이름을 붙인다. 끝나면 `python py/04_innodb_vs_pg.py teardown`으로 두 서버와 볼륨을 지운다.
    - 스크립트에는 `python -m pip install --user "psycopg[binary]" pymysql`이 필요하다.
- 5단계: WAL 보관용·백업용 볼륨과 복구용 서버(`pg-restore`, 포트 5433, 평소에는 뜨지 않음)를 추가했다. 보관 설정(`archive_mode`)은 실험 스크립트가 켰다가 끝나면 끈다.
- 6단계: MongoDB, Redis, Neo4j 서버를 `models` 묶음(profile)으로 추가했다. 평소에는 뜨지 않는다. 시작은 `docker compose --profile models up -d mongo redis neo4j`, 종료는 `docker compose --profile models stop mongo redis neo4j`. 실험 스크립트에는 `python -m pip install --user pymongo redis neo4j`가 필요하다. 이 스크립트는 Redis의 모든 키와 Neo4j의 모든 노드를 지우므로 실습 전용 서버에서만 돌린다.
- 7단계: 열 저장 DB(DuckDB)를 PostgreSQL과 같은 Docker 가상 머신에서 돌리려고 `olap` 컨테이너를 `olap` 묶음(profile)으로 추가했다. 두 DB는 `olapdata` 볼륨의 같은 CSV를 읽는다. PostgreSQL(`docker compose up -d`)이 먼저 떠 있어야 한다. 시작은 `docker compose --profile olap up -d --build olap`, 실행은 `docker compose exec olap python /lab/py/07_olap.py prepare load` 뒤에 다른 실험, 종료는 `docker compose --profile olap stop olap`. Git Bash에서 실행하면 컨테이너 경로가 바뀌므로 `MSYS_NO_PATHCONV=1`을 먼저 설정한다.
- 8단계: 주 서버 1대와 대기 서버 2대(`pg-primary` 포트 5440, `pg-standby1` 5441, `pg-standby2` 5442)를 `repl` 묶음(profile)으로 추가했다. 평소에는 뜨지 않는다. 서버 생성은 `python py/08_replication.py setup`, 실험 하나만 돌리기는 `python py/08_replication.py lag`처럼 실험 이름을 붙인다. 끝나면 `python py/08_replication.py teardown`으로 세 서버와 볼륨을 지운다. 스크립트에는 `python -m pip install --user "psycopg[binary]"`가 필요하다.
- 9단계: 샤드 서버 3대(`pg-shard1` 포트 5450, `pg-shard2` 5451, `pg-shard3` 5452)를 `dist` 묶음(profile)으로 추가했다. 평소에는 뜨지 않는다.
    - 서버마다 CPU 1개, 메모리 512 MB로 묶었고, 2단계 커밋 실험을 위해 `max_prepared_transactions=20`을 켰다.
    - 실험은 `python py/09_distributed.py queries`처럼 실험 이름을 붙여 돌린다. 끝나면 `python py/09_distributed.py teardown`으로 세 서버와 볼륨을 지운다.
    - 쓰기 부하는 기존 `postgres` 컨테이너 안의 `pgbench`로 보내므로 그 서버가 떠 있어야 한다.
    - 지연 실험(`pacelc`)은 8단계 복제 서버를 다시 만들어 쓰고, 끝나면 지운다.
    - 세 서버가 같은 컴퓨터의 디스크를 나눠 쓰므로, 진짜 여러 대나 지역 간 지연을 재현하지는 못한다.
- 10단계: 실험용 서버 `pg-ops`(PostgreSQL 17, 포트 5460), 커넥션 풀러 `pgbouncer`(PgBouncer 1.26.1, 포트 6432), 업그레이드 실험용 `pg-old`(PostgreSQL 16, 포트 5461)를 `ops` 묶음(profile)으로 추가했다. 평소에는 뜨지 않는다.
    - `pg-ops`는 CPU 코어 2개(`cpuset`)와 메모리 1 GB로 묶었다. 풀러 설정은 `lab/ops/pgbouncer.ini`(트랜잭션 풀링, 서버 접속 최대 16개)다.
    - 실험은 `python py/10_operations.py schema_change`처럼 실험 이름을 붙여 돌린다. 끝나면 `python py/10_operations.py teardown`으로 세 서버와 볼륨을 지운다.
    - 쓰기 부하는 기존 `postgres` 컨테이너 안의 `pgbench`로 보내므로 그 서버가 떠 있어야 한다. 기존 서버의 데이터는 건드리지 않는다.

## 문서를 고치고 HTML로 보는 방법

원본은 md 파일이다. 읽을 때는 같은 이름의 HTML 파일을 브라우저로 연다.

md를 고친 뒤에는 `db` 폴더에서 아래 명령으로 HTML을 다시 만든다.

```
python tools/build_html.py
```

- 처음 한 번은 `python -m pip install --user markdown`으로 변환 패키지를 설치한다.
- `README.md`는 `index.html`이 된다.
- 이름이 `_`로 시작하는 파일(틀)은 변환하지 않는다.

## 폴더 안내

| 파일 | 용도 |
|---|---|
| `README.md` | 이 문서. 학습 방법과 진행 상황 |
| `00-selection-questions.md` | 선택 기준 질문과 학습 순서 |
| `_template.md` | 주제 정리 틀. 새 주제를 시작할 때 복사한다 |
| `assets/style.css` | HTML 페이지가 함께 쓰는 스타일 |
| `tools/build_html.py` | md를 HTML로 바꾸는 스크립트 |
| `lab/` | 실험 환경과 실험용 SQL |

## 함께 읽을 자료

- 중심 책: 『데이터 중심 애플리케이션 설계』(Martin Kleppmann)
- [PostgreSQL 공식 문서](https://www.postgresql.org/docs/)
- 회사 기술 블로그의 장애·교체 사례. 주제별로 찾아서 정리 파일의 "실제 사례"에 적는다.
