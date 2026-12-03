#!/bin/sh
# 19단계: 주 DB 를 처음 만들 때 한 번 돈다(공식 이미지의 /docker-entrypoint-initdb.d). 복제 계정과 접속 규칙을 더한다.
# 비밀번호는 비밀 값 파일에서 psql 이 직접 읽는다(명령줄과 로그에 남지 않게)
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
\set pw `cat /run/secrets/repl_password`
CREATE ROLE replicator WITH REPLICATION LOGIN PASSWORD :'pw';
-- 복제본마다 복제 슬롯을 미리 만든다(immediately_reserve=true: 지금부터의 WAL 을 지우지 않는다). pg_basebackup 의 -C 로 만들게 두면
-- 두 복제본이 동시에 복사할 때 한쪽의 체크포인트가 다른 쪽이 아직 받지 않은 WAL 을 지워 복사가 실패했다(한 번 겪었다)
SELECT pg_create_physical_replication_slot('replica1', true);
SELECT pg_create_physical_replication_slot('replica2', true);
SQL
# 공식 이미지의 기본 규칙(host all all all scram-sha-256)은 복제 연결을 받지 않는다. 같은 묶음의 네트워크에서만 복제 연결을 받는다
echo "host replication replicator 172.30.29.0/24 scram-sha-256" >> "$PGDATA/pg_hba.conf"
