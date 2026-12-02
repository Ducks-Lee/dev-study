# syntax=docker/dockerfile:1
# 15단계: 도서 대여 API 이미지. 빌드 위치는 s15_deploy 폴더다(.dockerignore 가 넣을 파일만 고른다).
#
#   docker build -t books-api:<git 커밋> --build-arg APP_VERSION=<git 커밋> .            서버 이미지(runtime)
#   docker build --target fakes -t books-fakes:<git 커밋> .                              실습용 가짜 메일 서버를 더한 이미지
#
# 단계(stage)를 나눈 이유
# - deps: 패키지를 설치하는 단계. 설치 도구가 남기는 것(pip 캐시, 내려받은 파일)은 마지막 이미지에 들어가지 않는다.
#   코드보다 먼저 두어, 코드만 고치면 이 단계는 캐시를 그대로 쓴다(빌드 시간 비교는 results.txt)
# - base: 설치된 가상 환경(/opt/venv)과 코드만 복사한다
# - fakes: base 에 가짜 SMTP 서버(aiosmtpd)를 더한다. 시험용 도구라 서버 이미지에는 넣지 않는다
# - runtime(마지막 단계라 --target 이 없으면 이것을 만든다): base 를 root 가 아닌 사용자(app, uid 10001)로 돌린다
# 바탕 이미지는 태그와 함께 digest(내용의 해시)로 고정한다. 태그(3.14-slim)는 새 판이 나오면 다른 이미지를 가리킨다.
# digest 는 이 컴퓨터에 받아 둔 이미지에서 읽었다: docker image inspect python:3.14-slim --format '{{index .RepoDigests 0}}'
ARG PYTHON_IMAGE=python:3.14-slim@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604

FROM ${PYTHON_IMAGE} AS deps
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1 PIP_ROOT_USER_ACTION=ignore
RUN python -m venv /opt/venv
COPY deploy/requirements-runtime.txt /tmp/requirements-runtime.txt
# --no-deps: lock 파일에 적은 것만 설치한다(적지 않은 의존 패키지를 pip 가 몰래 고르지 않게). pip check 가 빠진 의존성을 찾으면 빌드가 멈춘다
RUN /opt/venv/bin/pip install --no-deps -r /tmp/requirements-runtime.txt && /opt/venv/bin/pip check

FROM ${PYTHON_IMAGE} AS base
ARG APP_VERSION=dev
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    BOOKS_VERSION=${APP_VERSION}
RUN groupadd --system --gid 10001 app && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app
WORKDIR /app
COPY --from=deps /opt/venv /opt/venv
# 코드는 root 소유로 두고 app 사용자는 읽기만 한다(서버가 뚫려도 코드를 바꾸지 못하게). 바이트코드는 빌드할 때 미리 만든다
COPY problems.py setup_db.py worker.py scheduler.py reconcile.py alembic.ini log_config.json ./
COPY migrations/ migrations/
COPY layered/ layered/
RUN python -m compileall -q /app

FROM base AS fakes
RUN pip install --no-cache-dir --no-deps aiosmtpd==1.4.6 atpublic==9.0.0 attrs==26.1.0 && pip check
COPY fake_smtp_server.py fake_payment_server.py ./
USER app
CMD ["python", "fake_smtp_server.py", "--port", "8280"]

FROM base AS runtime
USER app
EXPOSE 8000
# exec 형식(대괄호): 셸을 거치지 않아 docker stop 의 SIGTERM 이 uvicorn 에 바로 간다. 받으면 새 연결을 받지 않고,
# 처리 중인 요청을 최대 20초 기다린 뒤 끝낸다. 셸 형식이면 셸이 신호를 넘기지 않아 10초 뒤 SIGKILL 로 끊긴다
CMD ["uvicorn", "layered.main:app", "--host", "0.0.0.0", "--port", "8000", "--http", "h11", "--no-proxy-headers", \
     "--no-access-log", "--no-server-header", "--log-config", "log_config.json", "--timeout-graceful-shutdown", "20"]

