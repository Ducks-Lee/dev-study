# syntax=docker/dockerfile:1
# 20–21단계: 나눈 서비스(대여, 결제, 알림, 21단계의 포인트)와 가짜 결제 대행사가 함께 쓰는 이미지. 무엇을 띄울지는 compose.yml 의 command 가 정한다.
# 빌드 위치는 s21_consistency 폴더다(넣을 파일은 split/Dockerfile.dockerignore 가 고른다):
#   docker build -f split/Dockerfile -t books-consist:<내용 해시> .
# 실제로는 서비스마다 저장소와 이미지를 따로 두는 경우가 많다. 이 실습은 한 이미지로 만들어 빌드를 한 번만 한다(20-services.md).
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
COPY split/ split/
RUN python -m compileall -q /app
USER app
EXPOSE 8000
