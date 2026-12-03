"""응용 계층: 로그인, 요청마다 누구인지 확인하기(인증), 로그아웃, 토큰 새로 고침, 계정 정지.

인증 방식(mode)을 세 가지로 바꿔 가며 비교한다. 세 방식 모두 클라이언트는 받은 값을
`Authorization: Bearer <값>` 헤더에 담아 보낸다. 보내는 방법을 같게 두어야, 차이가 "서버가 로그인 상태를
조회하는가" 하나로 좁혀진다.

- "session":      로그인하면 무작위 세션 토큰을 주고, 서버 저장소(sessions 표)에 그 해시를 둔다.
                  요청마다 저장소를 조회한다. 로그아웃이나 계정 정지는 저장소의 행을 지우면 바로 효과가 난다
- "jwt":          로그인하면 서명한 JWT(짧게 사는 접근 토큰)와 새로 고침 토큰을 준다.
                  요청마다 서명과 만료만 확인하고 저장소는 보지 않는다. 로그아웃이나 정지는 접근 토큰이 만료될 때까지 효과가 없다
- "jwt_denylist": jwt 와 같되, 요청마다 차단 목록(token_denylist 표)을 조회한다. 로그아웃한 토큰은 바로 막힌다.
                  다만 차단 목록은 "토큰 번호(jti)"로 막으므로, 서버가 모르는 토큰(정지된 회원이 가진 토큰)은 막지 못한다

새로 고침 토큰(jwt 계열): 접근 토큰이 만료되면 새로 고침 토큰으로 새 접근 토큰을 받는다. 새로 고침 토큰은
서버 저장소에 해시로 두고, 쓸 때마다 새것으로 바꾼다(한 번 쓴 것은 지운다). 계정을 정지하면 새로 고침 토큰을 지우므로,
정지된 회원은 지금 가진 접근 토큰이 만료되는 순간부터 아무것도 못 한다.

비밀번호 확인에서 지키는 것
- 이메일이 없을 때와 비밀번호가 틀렸을 때 같은 오류 문장을 쓴다(어떤 이메일이 가입됐는지 알려 주지 않으려고)
- 이메일이 없을 때도 가짜 해시로 한 번 확인한다. 안 하면 "없는 이메일"은 해시 계산을 건너뛰어 응답이 빨라지고,
  응답 시간으로 가입 여부가 드러난다. equalize_timing=False 는 이 차이를 실험으로 재려고 둔 설정이다
"""

import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from . import domain
from .domain import AccountSuspended, Principal, Unauthenticated
from .ports import InvalidToken, PasswordHasher, Repository, TokenCodec

MODES = ("session", "jwt", "jwt_denylist")
LOGIN_FAILED = "이메일 또는 비밀번호가 맞지 않습니다"


def token_hash(token: str) -> str:
    """서버 저장소에는 토큰 원문 대신 이 값을 둔다. 저장소가 새어도 그 값으로 바로 로그인할 수는 없다."""
    return hashlib.sha256(token.encode()).hexdigest()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class AuthService:
    def __init__(self, repo: Repository, hasher: PasswordHasher, mode: str = "session",
                 codec: TokenCodec | None = None, access_ttl: float = 900, refresh_ttl: float = 14 * 86400,
                 session_ttl: float = 8 * 3600, equalize_timing: bool = True, csrf_key: bytes | None = None):
        if mode not in MODES:
            raise ValueError(f"mode 는 {MODES} 중 하나여야 한다: {mode}")
        if mode != "session" and codec is None:
            raise ValueError("jwt 계열 방식에는 codec 이 필요하다")
        self.repo, self.hasher, self.mode, self.codec = repo, hasher, mode, codec
        self.access_ttl, self.refresh_ttl, self.session_ttl = access_ttl, refresh_ttl, session_ttl
        self.equalize_timing = equalize_timing
        self._csrf_key = csrf_key or secrets.token_bytes(32)
        self._dummy_hash = hasher.hash(secrets.token_urlsafe(16))

    # --- 로그인 ---
    def login(self, email: str, password: str) -> dict:
        with self.repo.transaction():
            found = self.repo.find_credentials(email)
        if found is None:
            if self.equalize_timing:
                self.hasher.verify(self._dummy_hash, password)
            raise Unauthenticated(LOGIN_FAILED)
        member, stored = found
        if not self.hasher.verify(stored, password):  # 수십 ms 걸리므로 트랜잭션(DB 연결) 밖에서 한다
            raise Unauthenticated(LOGIN_FAILED)
        with self.repo.transaction():
            return self._issue(member.id)

    def _issue(self, member_id: int) -> dict:
        """토큰을 만든다. 열린 트랜잭션 안에서 부른다.

        회원 행을 다시 읽어(PostgreSQL 저장소에서는 대여 잠금 설정과 관계없이 항상 FOR UPDATE 로 잠금) 정지 여부를 확인한 뒤 발급한다.
        비밀번호를 확인하는 사이에 정지가 커밋됐다면 여기서 막힌다. 정지(suspend)도 같은 방법으로 회원 행을 먼저 잠그므로,
        정지와 발급이 겹치면 나중에 온 쪽이 앞쪽의 커밋을 기다린다. 두 흐름 모두 "회원 행 → 세션 행" 순서로 잠가
        서로를 막고 기다리는 일(교착)을 피한다.
        """
        member = self.repo.get_member_for_auth(member_id)
        if member is None:
            raise Unauthenticated(LOGIN_FAILED)
        if member.suspended:
            raise AccountSuspended(f"회원 {member.id}번의 계정은 정지됐습니다", member_id=member.id)
        now = utcnow()
        if self.mode == "session":
            token = secrets.token_urlsafe(32)
            self.repo.add_session(token_hash(token), member.id, now + timedelta(seconds=self.session_ttl), "session")
            return {"access_token": token, "token_type": "Bearer", "expires_in": int(self.session_ttl)}
        access = self.codec.encode({"sub": str(member.id), "role": member.role, "jti": uuid.uuid4().hex,
                                    "iat": now, "exp": now + timedelta(seconds=self.access_ttl)})
        refresh = secrets.token_urlsafe(32)
        self.repo.add_session(token_hash(refresh), member.id, now + timedelta(seconds=self.refresh_ttl), "refresh")
        return {"access_token": access, "token_type": "Bearer", "expires_in": int(self.access_ttl),
                "refresh_token": refresh}

    # --- CSRF 토큰(세션 방식에서 쿠키로 로그인할 때) ---
    def csrf_token(self, session_token: str) -> str:
        """세션 토큰에 묶인 CSRF 토큰: HMAC-SHA256(서버 비밀 키, 세션 토큰).
        서버 비밀 키를 모르면 만들 수 없고, 세션마다 값이 다르다(OWASP 의 서명된 이중 제출 방식)."""
        return hmac.new(self._csrf_key, session_token.encode(), hashlib.sha256).hexdigest()

    def check_csrf(self, session_token: str, sent: str) -> bool:
        return hmac.compare_digest(self.csrf_token(session_token).encode(), sent.encode())

    # --- 요청마다: 누구인가 ---
    def authenticate(self, token: str) -> Principal:
        if self.mode == "session":
            with self.repo.transaction():
                member = self.repo.find_session(token_hash(token), "session", utcnow())
            if member is None:
                raise Unauthenticated("로그인이 필요합니다. 토큰이 없거나 만료됐거나 로그아웃된 토큰입니다")
            if member.suspended:  # 정지할 때 세션을 지우므로 보통은 여기까지 오지 않는다. 마지막 방어다
                raise AccountSuspended(f"회원 {member.id}번의 계정은 정지됐습니다", member_id=member.id)
            return Principal(member.id, member.role)
        claims = self._claims(token)
        if self.mode == "jwt_denylist":
            with self.repo.transaction():
                denied = self.repo.is_token_denied(claims["jti"])
            if denied:
                raise Unauthenticated("로그아웃된 토큰입니다")
        return Principal(claims["sub"], claims["role"])

    def _claims(self, token: str) -> dict:
        """서명과 만료를 확인하고, 내용의 모양(회원 번호는 양의 정수, 역할은 member 또는 admin)까지 확인한다.
        서명이 맞아도 모양이 틀리면 401 이다(서버 오류 500 이 아니라)."""
        try:
            claims = self.codec.decode(token)
        except InvalidToken as e:
            raise Unauthenticated(f"토큰을 확인하지 못했습니다({e})") from e
        sub, role = claims.get("sub"), claims.get("role")
        if not (isinstance(sub, str) and sub.isascii() and sub.isdigit() and 0 < int(sub) < 2**63) \
                or role not in domain.ROLES or not isinstance(claims.get("jti"), str):
            raise Unauthenticated("토큰 내용의 모양이 맞지 않습니다")
        return {**claims, "sub": int(sub)}

    def forget_issued_tokens(self) -> None:
        """초기화할 때 부른다. 지금까지 발급한 JWT 를 모두 무효로 만든다(서명 키를 바꾼다).
        세션 토큰과 새로 고침 토큰은 저장소를 비울 때 함께 지워지므로 따로 할 일이 없다."""
        if self.codec is not None:
            self.codec.rotate()

    # --- 로그아웃 ---
    def logout(self, who: Principal, token: str, refresh_token: str | None = None) -> None:
        """지금 쓴 토큰으로 로그아웃한다. 방식마다 효과가 다르다(이 파일 머리말 참고).
        본문에 새로 고침 토큰을 함께 보내면 그것도 지운다. 남의 새로 고침 토큰이면 지우지 않는다."""
        claims = None
        if self.mode == "jwt_denylist":
            try:
                claims = self._claims(token)
            except Unauthenticated:
                claims = None  # 그 사이 만료됐으면 막을 필요가 없다
        with self.repo.transaction():
            if self.mode == "session":
                self.repo.delete_session(token_hash(token))
                return
            if refresh_token:
                self.repo.delete_session(token_hash(refresh_token), member_id=who.member_id)
            if claims is not None:
                # 차단 목록의 행은 토큰이 만료되면 필요 없다. 그 시각을 함께 두어 나중에 지울 수 있게 한다
                self.repo.deny_token(claims["jti"], datetime.fromtimestamp(claims["exp"], timezone.utc))

    # --- 새로 고침(jwt 계열) ---
    def refresh(self, refresh_token: str) -> dict:
        """새로 고침 토큰을 지우고 새 토큰을 준다. 지우기와 발급을 한 트랜잭션에서 해서,
        발급하다 실패하면 지우기도 취소된다(그 새로 고침 토큰으로 다시 시도할 수 있다)."""
        if self.mode == "session":
            raise Unauthenticated("세션 방식에는 새로 고침 토큰이 없습니다")
        hashed, now = token_hash(refresh_token), utcnow()
        with self.repo.transaction():
            # 정지(suspend)와 같은 순서로 잠근다: 회원 행 → 세션 행
            owner = self.repo.find_session(hashed, "refresh", now)
            if owner is not None:
                self.repo.get_member_for_auth(owner.id)
            member = self.repo.take_session(hashed, "refresh", now) if owner is not None else None  # 찾고 지우기를 한 번에
            if member is None:
                raise Unauthenticated("새로 고침 토큰이 없거나 만료됐습니다")
            return self._issue(member.id)

    # --- 관리자 작업 ---
    def suspend(self, who: Principal, member_id: int) -> int:
        """계정을 정지하고 그 회원의 세션과 새로 고침 토큰을 모두 지운다. 지운 개수를 돌려준다."""
        domain.ensure_admin(who)
        with self.repo.transaction():
            if self.repo.get_member_for_auth(member_id) is None:
                raise domain.not_found("member", member_id)
            self.repo.set_suspended(member_id, True)
            return self.repo.delete_sessions_of(member_id)
