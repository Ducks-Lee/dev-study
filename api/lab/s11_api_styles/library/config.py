"""조립 지점: 환경 변수를 읽어 설정 값을 만든다. 잘못된 값은 서버를 켤 때 멈춘다(첫 요청의 500 이 되지 않게).

앞 단계에서 반복된 지적에 맞춰 다음을 지킨다.
- 환경 변수가 "없음"과 "빈 문자열"을 구분한다. 없으면 기본값, 빈 문자열이면 잘못된 값으로 보고 멈춘다
- 숫자는 범위를 검사한다(0, 음수, 아주 큰 수, nan 을 거절)

| 환경 변수 | 뜻 | 기본값 |
|---|---|---|
| BOOKS_STORE | pg 또는 memory | pg |
| BOOKS_DATABASE_URL | PostgreSQL 주소 | postgresql://api:api@127.0.0.1:5470/library_s11 |
| BOOKS_JWT_SECRET | 토큰 서명 키(32바이트 이상) | 없으면 켤 때마다 무작위 |
| BOOKS_GRAPHQL_LOADER | dataloader(번호를 모아 읽기) 또는 naive(하나씩 읽기, 비교용) | dataloader |
| BOOKS_GRAPHQL_LIMITS | on 또는 off(깊이·별칭·토큰·비용 제한, off 는 실험용) | on |
| BOOKS_GRAPHQL_MAX_DEPTH | 쿼리 깊이 상한(1–50) | 8 |
| BOOKS_GRAPHQL_MAX_COST | 쿼리 비용 상한(1–1000000) | 2000 |
| BOOKS_GRAPHQL_INTROSPECTION | on 또는 off | off |
| BOOKS_GRPC_PORT | gRPC 서버 포트(1–65535) | 50076 |
| BOOKS_GRPC_EVENT_DELAY | 대여 이벤트 사이 기다리는 초(0–5, deadline 실험용) | 0 |
"""

import math
import os
import secrets
from dataclasses import dataclass

DEFAULT_URL = "postgresql://api:api@127.0.0.1:5470/library_s11"


class ConfigError(ValueError):
    pass


def database_url() -> str:
    """서버용 DB 주소(setup_db.py 와 시험 도우미 pg_support 가 쓴다). 빈 문자열이면 load_settings 와 같이 멈춘다."""
    url = os.environ.get("BOOKS_DATABASE_URL", DEFAULT_URL)
    if not url.startswith(("postgresql://", "postgres://")):
        raise ConfigError("BOOKS_DATABASE_URL 은 postgresql:// 로 시작해야 한다")
    return url


@dataclass(frozen=True)
class Settings:
    store: str = "pg"
    database_url: str = DEFAULT_URL
    jwt_secret: str = ""
    graphql_loader: str = "dataloader"
    graphql_limits: bool = True
    graphql_max_depth: int = 8
    graphql_max_cost: int = 2000
    graphql_introspection: bool = False
    grpc_port: int = 50076
    grpc_event_delay: float = 0.0


def _choice(env: dict, name: str, default: str, allowed: tuple[str, ...]) -> str:
    value = env.get(name)
    if value is None:
        return default
    if value not in allowed:
        raise ConfigError(f"{name} 는 {', '.join(allowed)} 중 하나여야 한다(지금 {value!r})")
    return value


def _int(env: dict, name: str, default: int, low: int, high: int) -> int:
    value = env.get(name)
    if value is None:
        return default
    try:
        number = int(value)
    except ValueError:
        raise ConfigError(f"{name} 는 정수여야 한다(지금 {value!r})") from None
    if not low <= number <= high:
        raise ConfigError(f"{name} 는 {low} 이상 {high} 이하여야 한다(지금 {number})")
    return number


def _float(env: dict, name: str, default: float, low: float, high: float) -> float:
    value = env.get(name)
    if value is None:
        return default
    try:
        number = float(value)
    except ValueError:
        raise ConfigError(f"{name} 는 숫자여야 한다(지금 {value!r})") from None
    if not math.isfinite(number) or not low <= number <= high:
        raise ConfigError(f"{name} 는 {low} 이상 {high} 이하여야 한다(지금 {value!r})")
    return number


def load_settings(env: dict | None = None) -> Settings:
    env = dict(os.environ if env is None else env)
    secret = env.get("BOOKS_JWT_SECRET")
    if secret is None:
        secret = secrets.token_urlsafe(48)  # 없으면 켤 때마다 새로 만든다. 다시 켜면 예전 토큰은 모두 무효
    elif len(secret.encode()) < 32:
        raise ConfigError(f"BOOKS_JWT_SECRET 는 32바이트 이상이어야 한다(지금 {len(secret.encode())}바이트)")
    url = env.get("BOOKS_DATABASE_URL", DEFAULT_URL)
    if not url.startswith(("postgresql://", "postgres://")):
        raise ConfigError("BOOKS_DATABASE_URL 은 postgresql:// 로 시작해야 한다")
    return Settings(
        store=_choice(env, "BOOKS_STORE", "pg", ("pg", "memory")),
        database_url=url,
        jwt_secret=secret,
        graphql_loader=_choice(env, "BOOKS_GRAPHQL_LOADER", "dataloader", ("dataloader", "naive")),
        graphql_limits=_choice(env, "BOOKS_GRAPHQL_LIMITS", "on", ("on", "off")) == "on",
        graphql_max_depth=_int(env, "BOOKS_GRAPHQL_MAX_DEPTH", 8, 1, 50),
        graphql_max_cost=_int(env, "BOOKS_GRAPHQL_MAX_COST", 2000, 1, 1_000_000),
        graphql_introspection=_choice(env, "BOOKS_GRAPHQL_INTROSPECTION", "off", ("on", "off")) == "on",
        grpc_port=_int(env, "BOOKS_GRPC_PORT", 50076, 1, 65535),
        grpc_event_delay=_float(env, "BOOKS_GRPC_EVENT_DELAY", 0.0, 0.0, 5.0),
    )
