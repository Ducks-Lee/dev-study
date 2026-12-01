#!/bin/bash
# 8단계: 주 서버를 처음 만들 때 한 번 실행된다(/docker-entrypoint-initdb.d).
# 대기 서버가 복제 연결(replication)로 접속할 수 있게 허용한다.
set -e
echo "host replication all all scram-sha-256" >> "$PGDATA/pg_hba.conf"
