"""시험과 실험이 함께 쓰는 준비 코드: 예제 회원의 비밀번호, 구성 만들기, 로그인 도우미.

비밀번호: 실행할 때마다 무작위로 만든다(SEED_PASSWORD). 파일에 비밀번호 값을 적지 않으려는 것이다.
JWT 서명 키도 실행할 때마다 무작위로 만든다.

비밀번호 해시: 시험은 대부분 CHEAP_HASHER(argon2id, time_cost=1, memory_cost=8KiB, parallelism=1)를 쓴다.
기본 설정(64MiB)으로 로그인할 때마다 해시를 계산하면 시험이 느려지기 때문이다. 이 설정은 시험 전용이며
서버(main.py)는 argon2-cffi 기본 설정을 쓴다. 기본 설정으로 도는 시험도 따로 하나 둔다(test_passwords.py).
"""

import secrets

from fastapi.testclient import TestClient

from layered import main
from layered.auth_service import AuthService
from layered.cursor_codec import HmacCursorCodec
from layered.jwt_codec import JwtCodec
from layered.main import Services
from layered.memory_gateway import MemoryPaymentGateway
from layered.payment_service import PaymentService
from layered.passwords import Argon2Hasher
from layered.services import LibraryService
from layered.notification_service import NotificationService
from layered.memory_mailer import MemoryMailer

SEED_PASSWORD = secrets.token_urlsafe(18)  # 이 실행에서만 쓰는 예시 비밀번호
CHEAP_HASHER = Argon2Hasher(time_cost=1, memory_cost=8, parallelism=1)
MEMBER1, MEMBER2, ADMIN = "minjun@example.com", "seoyeon@example.com", "admin@example.com"
TYPE = "https://example.com/problems/"
CURSOR_KEY = secrets.token_bytes(32)  # 7단계: 커서 서명 키. 시험이 "서명은 맞지만 내용이 틀린 커서"를 만들 때도 쓴다


def make_services(repo, mode: str = "session", hide_foreign: bool = True, access_ttl: float = 900,
                  hasher=CHEAP_HASHER, payments=None, notifications=None, notify_mode: str = "queue",
                  **auth_options) -> Services:
    """10단계: payments 를 주지 않으면 가짜 결제 서비스(늘 성공)와 기다리지 않는 sleep 으로 결제 응용 서비스를 만든다.
    14단계: notifications 를 주지 않으면 가짜 메일(MemoryMailer)로 알림 응용 서비스를 만든다. notify_mode=queue 면
    대여할 때 같은 트랜잭션에서 대여 확인 작업도 넣는다(아웃박스)."""
    auth = AuthService(repo, hasher, mode=mode, codec=JwtCodec(secrets.token_urlsafe(48)),
                       access_ttl=access_ttl, **auth_options)
    library = LibraryService(repo, hide_foreign=hide_foreign, cursors=HmacCursorCodec(CURSOR_KEY), outbox=notify_mode == "queue")
    if payments is None:
        payments = PaymentService(repo, MemoryPaymentGateway(), sleep=lambda seconds: None, hide_foreign=hide_foreign)
    if notifications is None:
        notifications = NotificationService(repo, MemoryMailer(), hide_foreign=hide_foreign, mode=notify_mode)
    return Services(library, auth, hasher, SEED_PASSWORD, debug_routes=True, payments=payments, notifications=notifications)


def make_client(services: Services, app=None) -> TestClient:
    """구성을 앱에 끼우고, 예제 데이터를 넣은 시험용 클라이언트를 돌려준다.
    세션 쿠키에 Secure 를 붙였으므로 https 주소로 보낸다(http 로 보내면 클라이언트가 쿠키를 돌려보내지 않는다).
    8단계: app 을 주면 그 앱(main.create_app(버전 방식))을 쓴다. 없으면 기본 앱(path 방식)."""
    main.set_services(services)
    client = TestClient(app or main.app, base_url="https://testserver")
    seed(services)
    return client


def seed(services: Services) -> None:
    """예제 데이터를 처음 상태로. 13단계부터 POST /_debug/reset 은 관리자만 쓰므로, 시험은 저장소를 직접 되돌린다(그 주소가 하는 일과 같다)."""
    services.library.repo.reset(services.seed_hashes())
    services.auth.forget_issued_tokens()


def admin_headers(client: TestClient) -> dict:
    """실습용 주소(/_debug/*)를 부를 관리자 토큰 헤더. 쿠키는 남기지 않는다(login 의 keep_cookies=False)."""
    return bearer(login(client, ADMIN)["access_token"])


def login(client: TestClient, email: str, password: str = SEED_PASSWORD, keep_cookies: bool = False) -> dict:
    """로그인하고 응답 본문(토큰)을 돌려준다. 세션 방식은 쿠키도 받는데, keep_cookies=False 면 지운다.
    지우지 않으면 뒤의 요청이 헤더 없이도 쿠키로 로그인돼, 헤더 방식 시험의 뜻이 흐려진다."""
    res = client.post("/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    if not keep_cookies:
        client.cookies.clear()
    return res.json()


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}
