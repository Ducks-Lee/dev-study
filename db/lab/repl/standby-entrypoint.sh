#!/bin/bash
# 8단계: 대기 서버 시작 스크립트.
# 데이터 폴더가 비어 있으면 주 서버($PRIMARY_HOST)에서 기본 백업(pg_basebackup)을 받아
# 복제 슬롯($SLOT)을 만들고 대기 서버 설정(standby.signal, primary_conninfo)을 쓴 뒤 시작한다.
set -e
DATA=/var/lib/postgresql/data
export PGPASSWORD=study
mkdir -p "$DATA"
chown -R postgres:postgres "$DATA"
chmod 700 "$DATA"
if [ ! -s "$DATA/PG_VERSION" ]; then
  until pg_isready -q -h "$PRIMARY_HOST" -U study -d study; do sleep 0.5; done
  gosu postgres pg_basebackup -h "$PRIMARY_HOST" -U study -D "$DATA" \
       -X stream -R -C -S "$SLOT" --checkpoint=fast
  # application_name 을 붙여야 주 서버의 synchronous_standby_names 에서 이 서버를 이름으로 고를 수 있다.
  echo "primary_conninfo = 'host=$PRIMARY_HOST port=5432 user=study password=study application_name=$NAME'" \
       >> "$DATA/postgresql.auto.conf"
fi
exec gosu postgres postgres -D "$DATA" -c hot_standby=on -c wal_log_hints=on -c cluster_name="$NAME"
