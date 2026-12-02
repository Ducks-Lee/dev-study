#!/bin/sh
# 19단계: 읽기 복제본의 시작 스크립트. 데이터 폴더가 비었으면 주 DB 를 통째로 복사(pg_basebackup)한 뒤 복제본으로 띄운다.
#   -R: 복제 설정(primary_conninfo, primary_slot_name)과 standby.signal 을 만든다. -S: 이 복제본 전용 복제 슬롯(주 DB 가 처음 뜰 때
#       primary-init.sh 가 만든다)을 쓴다. 복제본이 늦어도 주 DB 가 필요한 WAL 을 지우지 않는다. 대신 복제본이 오래 꺼져 있으면 주 DB 의 WAL 이 쌓인다
# 비밀번호는 비밀 값 파일을 postgres 만 읽을 수 있는 passfile 로 옮겨 쓴다(libpq 는 남도 읽을 수 있는 passfile 을 무시한다).
# primary_conninfo 에는 비밀번호가 아니라 passfile 경로만 들어간다
set -eu
: "${REPLICA_NAME:?}"
PASSFILE=/var/lib/postgresql/.pgpass
printf 'db:5432:replication:replicator:%s\n' "$(cat /run/secrets/repl_password)" > "$PASSFILE"
chown postgres:postgres "$PASSFILE"
chmod 600 "$PASSFILE"
mkdir -p "$PGDATA"
chown postgres:postgres "$PGDATA"
chmod 700 "$PGDATA"
if [ ! -s "$PGDATA/PG_VERSION" ]; then
  until gosu postgres pg_isready -h db -p 5432 -q; do sleep 1; done
  gosu postgres pg_basebackup -h db -p 5432 -U replicator -D "$PGDATA" -X stream -R -S "$REPLICA_NAME" \
    -d "application_name=$REPLICA_NAME passfile=$PASSFILE" --no-password --checkpoint=fast
fi
exec docker-entrypoint.sh "$@"
