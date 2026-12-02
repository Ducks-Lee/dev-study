"""13단계: 비밀 값 찾기(secret_scan.py)의 규칙 시험. 진짜처럼 보이는 값은 파일에 그대로 쓰지 않고 실행할 때 이어 붙여 만든다
(그래야 이 시험 파일 자체가 찾기 결과에 걸리지 않는다).

실행 (s19_scale 폴더에서): python -W ignore -m unittest test_secret_scan -v
"""

import unittest

import secret_scan

TEST_FILE = "api/lab/s19_scale/test_guard.py"
DOC_FILE = "api/README.md"


def rules(text: str, path: str = DOC_FILE) -> list[tuple[str, bool]]:
    return [(f.rule, f.allowed) for f in secret_scan.scan_text(text, "x", path)]


class Rules(unittest.TestCase):
    def test_finds_common_shapes(self):
        aws = "AKIA" + "Q" * 16
        github = "ghp" + "_" + "a1" * 20
        fine_grained = "github" + "_pat_" + "11ABCDEFG0" + "x1Y2z3" * 8
        key = "-----BEGIN " + "RSA PRIVATE KEY-----"
        self.assertEqual(rules(f"id = {aws}"), [("aws-access-key", False)])
        self.assertEqual(rules(f"token: {github}"), [("github-token", False)])
        self.assertEqual(rules(fine_grained), [("github-fine-grained-token", False)])
        self.assertEqual(rules(key), [("private-key", False)])
        self.assertEqual(rules('db = "postgresql://svc:' + 'Hunter2Hunter2@db.internal/app"'), [("url-credentials", False)])
        self.assertEqual(rules("password = '" + "S3cr3t" + "Value!'"), [("password-assignment", False)])

    def test_lab_values_are_allowed_but_counted(self):
        self.assertEqual(rules("postgresql://api:api@127.0.0.1:5470/library"), [("url-credentials", True)])
        self.assertEqual(rules('SECRET = "test-secret-" + "x"', TEST_FILE), [("password-assignment", True)])
        self.assertEqual(rules('password="example-pass1"', TEST_FILE), [("password-assignment", True)])
        self.assertEqual(rules('password = "short"'), [])  # 8글자보다 짧은 값은 보지 않는다

    def test_allow_is_bound_to_rule_file_and_exact_value(self):
        """13단계 2회차 교차검토: 전에는 값 어디에든 example 이 있으면 허용했고, DB 주소는 호스트 경계를 보지 않았다."""
        self.assertEqual(rules('password="example-pass1"'), [("password-assignment", False)])          # 시험 파일이 아니다
        self.assertEqual(rules('password="my-' + 'example-value"', TEST_FILE), [("password-assignment", False)])  # 값이 다르다
        self.assertEqual(rules("postgresql://api:" + "api@localhost.invalid/x"), [("url-credentials", False)])
        self.assertEqual(rules("https://app:" + "example-pass@127.0.0.1/x"), [("url-credentials", False)])  # 문서에는 허용 안 함
        self.assertEqual(rules("https://app:" + "example-pass@127.0.0.1/x", TEST_FILE), [("url-credentials", True)])

    def test_placeholder_password_is_allowed_only_in_test_files(self):
        line = 'put("x", f"postgresql://{svc}_svc:{pw}@db:5432/{svc}")'
        self.assertTrue(all(f.allowed for f in secret_scan.scan_text(line, "e", "api/lab/s20_services/experiment.py")))
        self.assertFalse(all(f.allowed for f in secret_scan.scan_text(line, "e", "api/lab/s20_services/layered/main.py")))
        real = 'u = "postgresql://svc:' + 'hunter2pass' + '@db:5432/x"'   # 소스에 주소 모양이 그대로 남지 않게 잇는다
        self.assertFalse(all(f.allowed for f in secret_scan.scan_text(real, "e", "api/lab/s20_services/experiment.py")))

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
