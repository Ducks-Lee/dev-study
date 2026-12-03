#!/bin/sh
# 20단계: 서비스마다 DB 와 계정을 따로 만든다(21단계: 포인트 서비스의 points, 22단계: 읽기 모델의 readmodel 을 더했다). 다른 서비스의 DB 에는 접속 권한(CONNECT)이 없다.
# 비밀번호는 /run/secrets/<서비스>_db_password 파일(split/secrets, 실험이 만든다. 16진수라 SQL 따옴표 문제가 없다)
set -eu
for svc in rental payment notify points readmodel; do
  pw=$(cat "/run/secrets/${svc}_db_password")
  psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres <<SQL
CREATE ROLE ${svc}_svc LOGIN PASSWORD '${pw}';
CREATE DATABASE ${svc} OWNER ${svc}_svc;
REVOKE CONNECT ON DATABASE ${svc} FROM PUBLIC;
SQL
done
