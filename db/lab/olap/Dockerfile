# 7단계: DuckDB(열 저장)를 PostgreSQL과 같은 Docker 가상 머신 안에서 돌리기 위한 실험용 이미지
FROM python:3.12.8-slim
RUN pip install --no-cache-dir duckdb==2.0.1 "psycopg[binary]==3.3.9"
WORKDIR /lab
CMD ["sleep", "infinity"]
