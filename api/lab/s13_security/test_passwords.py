"""인프라 시험: 비밀번호 해시(passwords.py)와 JWT 확인(jwt_codec.py). DB 없이 돈다.

실행 (s13_security 폴더에서): python -W ignore -m unittest test_passwords -v
"""

import base64
import json
import secrets
import unittest
from datetime import datetime, timedelta, timezone

import jwt

from layered.jwt_codec import JwtCodec
from layered.passwords import Argon2Hasher, SaltedSha256Hasher, Sha256Hasher
from layered.ports import InvalidToken

PASSWORD = secrets.token_urlsafe(12)  # 실행마다 새로 만드는 예시 값


class Hashers(unittest.TestCase):
    def test_argon2_default_parameters(self):
        """서버가 쓰는 기본 설정 그대로 해시하고 확인한다(시험 대부분은 값싼 설정을 쓰므로 하나는 기본 설정으로 돈다)."""
        hasher = Argon2Hasher()
        stored = hasher.hash(PASSWORD)
        self.assertTrue(stored.startswith("$argon2id$v=19$m=65536,t=3,p=4$"), stored)
        self.assertNotIn(PASSWORD, stored)
        self.assertTrue(hasher.verify(stored, PASSWORD))
        self.assertFalse(hasher.verify(stored, PASSWORD + "x"))

    def test_argon2_same_password_different_hash(self):
        hasher = Argon2Hasher(time_cost=1, memory_cost=8, parallelism=1)
        self.assertNotEqual(hasher.hash(PASSWORD), hasher.hash(PASSWORD))

    def test_argon2_broken_stored_value_is_false_not_error(self):
        self.assertFalse(Argon2Hasher().verify("not-a-hash", PASSWORD))

    def test_sha256_same_password_same_hash(self):
        self.assertEqual(Sha256Hasher().hash(PASSWORD), Sha256Hasher().hash(PASSWORD))

    def test_salted_sha256_differs_but_verifies(self):
        h = SaltedSha256Hasher()
        a, b = h.hash(PASSWORD), h.hash(PASSWORD)
        self.assertNotEqual(a, b)
        self.assertTrue(h.verify(a, PASSWORD))


def _b64(obj: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()


class Jwt(unittest.TestCase):
    def setUp(self):
        self.secret = secrets.token_urlsafe(48)
        self.codec = JwtCodec(self.secret)
        now = datetime.now(timezone.utc)
        self.claims = {"sub": "1", "role": "member", "jti": "abc", "exp": now + timedelta(minutes=5)}

    def test_round_trip(self):
        self.assertEqual(self.codec.decode(self.codec.encode(self.claims))["sub"], "1")

    def test_short_secret_rejected(self):
        with self.assertRaises(ValueError):
            JwtCodec("short")

    def test_wrong_secret_rejected(self):
        token = JwtCodec(secrets.token_urlsafe(48)).encode(self.claims)
        with self.assertRaises(InvalidToken):
            self.codec.decode(token)

    def test_tampered_payload_rejected(self):
        head, _, sig = self.codec.encode(self.claims).split(".")
        forged = ".".join([head, _b64({"sub": "3", "role": "admin", "jti": "abc", "exp": 4102444800}), sig])
        with self.assertRaises(InvalidToken):
            self.codec.decode(forged)

    def test_alg_none_rejected(self):
        """서명 없는 토큰(alg=none). 알고리즘을 HS256 으로 고정했으므로 받지 않는다."""
        forged = ".".join([_b64({"alg": "none", "typ": "JWT"}),
                           _b64({"sub": "3", "role": "admin", "jti": "x", "exp": 4102444800}), ""])
        with self.assertRaises(InvalidToken):
            self.codec.decode(forged)

    def test_expired_rejected(self):
        token = self.codec.encode({**self.claims, "exp": datetime.now(timezone.utc) - timedelta(seconds=1)})
        with self.assertRaises(InvalidToken):
            self.codec.decode(token)

    def test_missing_claims_rejected(self):
        for claims in ({"sub": "1"}, {k: v for k, v in self.claims.items() if k != "role"}):
            token = jwt.encode(claims, self.secret, algorithm="HS256")
            with self.assertRaises(InvalidToken):
                self.codec.decode(token)

    def test_issuer_and_audience_are_checked(self):
        """13단계: 같은 키로 서명했어도 발급자(iss)나 대상(aud)이 다르거나 없으면 받지 않는다(2회차 교차검토에서 재현: 전에는 받았다)."""
        from layered.jwt_codec import AUDIENCE, ISSUER
        exp = int((datetime.now(timezone.utc) + timedelta(minutes=5)).timestamp())
        base = {**self.claims, "exp": exp}
        good = jwt.encode({**base, "iss": ISSUER, "aud": AUDIENCE}, self.secret, algorithm="HS256")
        self.assertEqual(self.codec.decode(good)["sub"], self.claims["sub"])
        for claims in ({**base, "iss": "other-service", "aud": AUDIENCE}, {**base, "iss": ISSUER, "aud": "other-api"},
                       {**base, "aud": AUDIENCE}, {**base, "iss": ISSUER}):
            with self.subTest(iss=claims.get("iss"), aud=claims.get("aud")), self.assertRaises(InvalidToken):
                self.codec.decode(jwt.encode(claims, self.secret, algorithm="HS256"))

    def test_encode_adds_issuer_and_audience(self):
        from layered.jwt_codec import AUDIENCE, ISSUER
        payload = jwt.decode(self.codec.encode(self.claims), options={"verify_signature": False})
        self.assertEqual((payload["iss"], payload["aud"]), (ISSUER, AUDIENCE))

    def test_deeply_nested_header_is_invalid_not_crash(self):
        """머리말이 아주 깊게 중첩된 JSON 이면 PyJWT 2.13.0 은 RecursionError 를 낸다. 이것도 InvalidToken 으로 바꾼다."""
        forged = ".".join([base64.urlsafe_b64encode(("[" * 100000 + "]" * 100000).encode()).rstrip(b"=").decode(),
                           _b64({}), "x"])
        with self.assertRaises(InvalidToken):
            self.codec.decode(forged)

    def test_exp_is_whole_seconds(self):
        """만료 시각은 초 단위로 버림해 들어간다. 그래서 수명을 1초보다 잘게 정할 수 없다."""
        exp = datetime.now(timezone.utc).replace(microsecond=900000) + timedelta(seconds=60)
        payload = jwt.decode(self.codec.encode({**self.claims, "exp": exp}), options={"verify_signature": False})
        self.assertEqual(payload["exp"], int(exp.timestamp()))


if __name__ == "__main__":
    unittest.main()
