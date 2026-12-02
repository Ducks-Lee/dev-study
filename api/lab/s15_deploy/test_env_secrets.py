"""15단계: 비밀 값을 환경 변수 또는 파일(_FILE)에서 읽는 규칙. 단위 시험(파일은 임시 폴더에 만든다).

실행 (s15_deploy 폴더에서): python -m unittest test_env_secrets -v
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from layered import env_secrets, main
from layered.env_secrets import SecretConfigError


class Read(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def file(self, content: bytes) -> str:
        path = Path(self.dir.name) / "secret"
        path.write_bytes(content)
        return str(path)

    def read(self, env: dict, default=None):
        clean = {k: v for k, v in os.environ.items() if not k.startswith("BOOKS_X")}
        with mock.patch.dict(os.environ, {**clean, **env}, clear=True):
            return env_secrets.read("BOOKS_X", default)

    def test_plain_env(self):
        self.assertEqual(self.read({"BOOKS_X": "abc"}), "abc")

    def test_default_when_missing(self):
        self.assertEqual(self.read({}, "d"), "d")
        self.assertIsNone(self.read({}))

    def test_file(self):
        self.assertEqual(self.read({"BOOKS_X_FILE": self.file(b"from-file")}), "from-file")

    def test_strips_one_trailing_newline_only(self):
        self.assertEqual(self.read({"BOOKS_X_FILE": self.file(b"v\n")}), "v")
        self.assertEqual(self.read({"BOOKS_X_FILE": self.file(b"v\r\n")}), "v")
        self.assertEqual(self.read({"BOOKS_X_FILE": self.file(b"v\n\n")}), "v\n")
        self.assertEqual(self.read({"BOOKS_X_FILE": self.file(b" v ")}), " v ")

    def test_both_set_stops(self):
        with self.assertRaisesRegex(SecretConfigError, "함께"):
            self.read({"BOOKS_X": "a", "BOOKS_X_FILE": self.file(b"b")})

    def test_missing_file_stops_without_path(self):
        missing = str(Path(self.dir.name) / "no-such-secret-path")
        with self.assertRaises(SecretConfigError) as caught:
            self.read({"BOOKS_X_FILE": missing})
        self.assertNotIn("no-such-secret-path", str(caught.exception))

    def test_empty_path_stops(self):
        with self.assertRaises(SecretConfigError):
            self.read({"BOOKS_X_FILE": ""})

    def test_empty_file_stops(self):
        """2회차 교차검토: 빈 파일을 "키 없음"으로 읽으면 서버마다 무작위 키를 만든다. 받지 않는다."""
        for content in (b"", b"\n"):
            with self.assertRaisesRegex(SecretConfigError, "비었다"):
                self.read({"BOOKS_X_FILE": self.file(content)})

    def test_example_files_are_refused(self):
        """2회차 교차검토: secrets.example 의 파일을 그대로 복사해 쓰면 멈춘다."""
        examples = Path(__file__).resolve().parent / "deploy" / "secrets.example"
        for path in sorted(examples.iterdir()):
            with self.subTest(path.name), self.assertRaisesRegex(SecretConfigError, "예시 값"):
                self.read({"BOOKS_X_FILE": str(path)})


class Wiring(unittest.TestCase):
    """서버가 읽는 비밀 값이 모두 _FILE 을 받는다."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def test_cursor_secret_from_file(self):
        path = Path(self.dir.name) / "cursor"
        path.write_text("k" * 40 + "\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"BOOKS_CURSOR_SECRET_FILE": str(path)}):
            os.environ.pop("BOOKS_CURSOR_SECRET", None)
            self.assertEqual(main.cursor_key_from_env(), b"k" * 40)

    def test_database_url_from_file_conflicts_with_test_guard(self):
        """pg_support 는 BOOKS_DATABASE_URL 을 시험 DB 로 덮어쓴다. _FILE 까지 있으면 어느 쪽도 쓰지 않고 멈춘다."""
        from layered.pg_repo import database_url
        path = Path(self.dir.name) / "db"
        path.write_text("postgresql://app:example-pass@127.0.0.1:1/other\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"BOOKS_DATABASE_URL": "postgresql://a@127.0.0.1:1/test",
                                          "BOOKS_DATABASE_URL_FILE": str(path)}):
            with self.assertRaises(SecretConfigError):
                database_url()

    def test_database_url_file_alone(self):
        from layered.pg_repo import database_url
        path = Path(self.dir.name) / "db"
        path.write_text("postgresql://app:example-pass@127.0.0.1:5432/library\n", encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k != "BOOKS_DATABASE_URL"}
        with mock.patch.dict(os.environ, {**env, "BOOKS_DATABASE_URL_FILE": str(path)}, clear=True):
            self.assertEqual(database_url(), "postgresql://app:example-pass@127.0.0.1:5432/library")


if __name__ == "__main__":
    unittest.main()
