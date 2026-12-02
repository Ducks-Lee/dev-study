"""13단계: 비밀 값 찾기(secret_scan.py)의 규칙 시험. 진짜처럼 보이는 값은 파일에 그대로 쓰지 않고 실행할 때 이어 붙여 만든다
(그래야 이 시험 파일 자체가 찾기 결과에 걸리지 않는다).

실행 (s13_security 폴더에서): python -W ignore -m unittest test_secret_scan -v
"""

import unittest

import secret_scan


def rules(text: str) -> list[tuple[str, bool]]:
    return [(f.rule, f.allowed) for f in secret_scan.scan_text(text, "x")]


class Rules(unittest.TestCase):
    def test_finds_common_shapes(self):
        aws = "AKIA" + "Q" * 16
        github = "ghp" + "_" + "a1" * 20
        key = "-----BEGIN " + "RSA PRIVATE KEY-----"
        self.assertEqual(rules(f"id = {aws}"), [("aws-access-key", False)])
        self.assertEqual(rules(f"token: {github}"), [("github-token", False)])
        self.assertEqual(rules(key), [("private-key", False)])
        self.assertEqual(rules('db = "postgresql://svc:' + 'Hunter2Hunter2@db.internal/app"'), [("url-credentials", False)])
        self.assertEqual(rules("password = '" + "S3cr3t" + "Value!'"), [("password-assignment", False)])

    def test_lab_values_are_allowed_but_counted(self):
        self.assertEqual(rules("postgresql://api:api@127.0.0.1:5470/library"), [("url-credentials", True)])
        self.assertEqual(rules('SECRET = "test-secret-" + "x"'), [("password-assignment", True)])  # 시험용 가짜 키의 모양
        self.assertEqual(rules('password = "short"'), [])  # 8글자보다 짧은 값은 보지 않는다
        self.assertEqual(rules('password="example-pass1"'), [("password-assignment", True)])

    def test_nearby_comment_does_not_allow_real_token(self):
        """옆 주석에 example 이 있어도 토큰 자체는 허용하지 않는다. 내 컴퓨터가 아닌 호스트의 예시 계정도 허용하지 않는다."""
        github = "ghp" + "_" + "b2" * 20
        self.assertEqual(rules(f"token = {github}  # example 저장소용"), [("github-token", False)])
        self.assertEqual(rules("url = 'https://api:" + "api@db.internal/x'"), [("url-credentials", False)])

    def test_value_is_masked(self):
        found = secret_scan.scan_text("AKIA" + "Z" * 16, "f.txt")
        self.assertEqual(found[0].masked, "AKIA…(20글자)")
        self.assertNotIn("Z" * 16, repr(found))


if __name__ == "__main__":
    unittest.main()
