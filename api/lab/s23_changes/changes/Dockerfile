# syntax=docker/dockerfile:1
# 23단계: 판(v1–v4)마다 다르게 도는 회원 서비스와 무게 나눔 프록시가 함께 쓰는 이미지. 판은 환경 변수(APP_VERSION)로 고른다.
# 빌드 위치는 s23_changes 폴더다(넣을 파일은 changes/Dockerfile.dockerignore 가 고른다):
#   docker build -f changes/Dockerfile -t books-changes:<내용 해시> .
# 실제로는 판마다 이미지가 따로 있다. 이 실습은 한 이미지에 네 판을 넣고 환경 변수로 골라 빌드를 한 번만 한다.
ARG PYTHON_IMAGE=python:3.14-slim@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604

FROM ${PYTHON_IMAGE} AS deps
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1 PIP_ROOT_USER_ACTION=ignore
RUN python -m venv /opt/venv
COPY deploy/requirements-runtime.txt /tmp/requirements-runtime.txt
RUN /opt/venv/bin/pip install --no-deps -r /tmp/requirements-runtime.txt && /opt/venv/bin/pip check

FROM ${PYTHON_IMAGE}
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN groupadd --system --gid 10001 app && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app
WORKDIR /app
COPY --from=deps /opt/venv /opt/venv
COPY changes/ changes/
RUN python -m compileall -q /app
USER app
EXPOSE 8000
