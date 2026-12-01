"""12단계 인프라 시험: 구조화된 로그(JSON 한 줄), 요청 추적 번호 붙이기, 남기면 안 되는 값 가리기.

DB 와 서버 없이 돈다(빠른 묶음). 로그를 메모리(StringIO)에 쓰고 한 줄씩 JSON 으로 읽어 확인한다.
실행 (s12_tests_logging 폴더에서): python -W ignore -m unittest test_logging -v
"""

import io
import json
import logging
import unittest

from layered import logging_setup, request_context
from layered.logging_setup import MASK


class Capture:
    """이 시험만 쓰는 로거(test.logging.<번호>)에 진짜 처리기(make_handler)를 달고, 나온 줄을 돌려준다."""
    count = 0

    def __init__(self, fmt: str = "json"):
        Capture.count += 1
        self.stream = io.StringIO()
        self.logger = logging.getLogger(f"test.logging.{Capture.count}")
        self.logger.handlers.clear()
        self.logger.addHandler(logging_setup.make_handler(self.stream, fmt=fmt))
        self.logger.setLevel(logging.DEBUG)
        self.logger.propagate = False

    def lines(self) -> list[str]:
        return self.stream.getvalue().splitlines()

    def records(self) -> list[dict]:
        return [json.loads(line) for line in self.lines()]


class JsonLines(unittest.TestCase):
    def test_one_line_one_object_with_fields(self):
        cap = Capture()
        cap.logger.info("결제 성공", extra={"payment_id": 7, "attempts": 2})
        [rec] = cap.records()
        self.assertEqual((rec["level"], rec["message"], rec["payment_id"], rec["attempts"]), ("INFO", "결제 성공", 7, 2))
        self.assertTrue(rec["time"].endswith("Z"))  # UTC
        self.assertIsNone(rec["request_id"])        # 요청 밖

    def test_request_id_comes_from_context(self):
        cap = Capture()
        with request_context.bound("trace-1"):
            cap.logger.info("안")
        cap.logger.info("밖")
        self.assertEqual([r["request_id"] for r in cap.records()], ["trace-1", None])

    def test_newline_in_user_value_cannot_forge_a_line(self):
        """사용자가 보낸 값에 줄바꿈과 가짜 로그 줄을 넣어도 JSON 은 한 줄이다. 일반 문장 형식은 줄이 나뉜다(비교)."""
        evil = 'x\n{"level": "INFO", "message": "관리자 로그인 성공"}'
        json_cap, text_cap = Capture("json"), Capture("text")
        for cap in (json_cap, text_cap):
            cap.logger.warning("찾지 못한 제목 %s", evil)
        self.assertEqual(len(json_cap.lines()), 1)
        self.assertEqual(json_cap.records()[0]["message"], f"찾지 못한 제목 {evil}")
        self.assertEqual(len(text_cap.lines()), 2)  # 일반 문장 형식은 가짜 줄이 진짜 줄처럼 보인다

    def test_non_json_values_become_text(self):
        cap = Capture()
        cap.logger.info("값", extra={"obj": object(), "when": 1.5})
        rec = cap.records()[0]
        self.assertIsInstance(rec["obj"], str)
        self.assertEqual(rec["when"], 1.5)

    def test_exception_stack_goes_to_log(self):
        cap = Capture()
        try:
            raise ValueError("깨짐")
        except ValueError:
            cap.logger.exception("처리하지 못함")
        rec = cap.records()[0]
        self.assertEqual(rec["exc_type"], "ValueError")
        self.assertIn("Traceback", rec["stack"])
        self.assertIn("깨짐", rec["stack"])


class Redaction(unittest.TestCase):
    def test_sensitive_extra_keys_are_masked(self):
        cap = Capture()
        cap.logger.info("값", extra={"password": "hunter2-example", "Authorization": "Bearer abc", "idempotency_key": "k-1",
                                     "access_token": "t", "set-cookie": "sid=1", "api_key": "a", "payment_id": 3})
        rec = cap.records()[0]
        for key in ("password", "Authorization", "idempotency_key", "access_token", "set-cookie", "api_key"):
            self.assertEqual(rec[key], MASK, key)
        self.assertEqual(rec["payment_id"], 3)
        self.assertNotIn("hunter2", cap.stream.getvalue())

    def test_nested_values_are_masked(self):
        cap = Capture()
        cap.logger.info("헤더", extra={"headers": {"authorization": "Bearer abc", "accept": "application/json"}})
        rec = cap.records()[0]
        self.assertEqual(rec["headers"], {"authorization": MASK, "accept": "application/json"})

    def test_shapes_in_message_are_masked(self):
        jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl"
        cap = Capture()
        cap.logger.info("헤더 Authorization: Bearer %s", "opaque-token-123")
        cap.logger.info("토큰 %s 을 받았다", jwt)
        cap.logger.info("로그인 password=hunter2 token=abc idempotency-key=k-9")
        out = cap.stream.getvalue()
        for secret in ("opaque-token-123", jwt, "hunter2", "token=abc", "k-9"):
            self.assertNotIn(secret, out)
        self.assertIn(MASK, out)

    def test_exception_text_is_masked(self):
        cap = Capture()
        try:
            raise RuntimeError("upstream said token=abc123")
        except RuntimeError:
            cap.logger.exception("실패")
        self.assertNotIn("abc123", cap.stream.getvalue())

    def test_text_format_is_masked_too(self):
        """가리는 일은 형식(JSON, 문장)과 상관없이 필터가 먼저 한다."""
        cap = Capture("text")
        cap.logger.info("값", extra={"password": "hunter2"})
        self.assertNotIn("hunter2", cap.stream.getvalue())

    def test_email_keys_are_masked(self):
        cap = Capture()
        cap.logger.info("값", extra={"email": "someone@example.com", "member_email": "x@example.com", "member_id": 7})
        rec = cap.records()[0]
        self.assertEqual((rec["email"], rec["member_email"], rec["member_id"]), (MASK, MASK, 7))

    def test_objects_are_masked_after_becoming_text(self):
        """문자열이 아닌 객체도 형식이 나중에 문자열로 바꾸기 전에 필터가 먼저 바꿔 가린다."""
        class Holder:
            def __str__(self):
                return "Holder(password=hunter2)"

        cap = Capture()
        cap.logger.info("값", extra={"obj": Holder()})
        self.assertNotIn("hunter2", cap.stream.getvalue())

    def test_original_exception_is_dropped_after_masking(self):
        """필터가 예외 내용을 가린 뒤 원래 예외 객체를 지운다. 그래서 다른 형식(파이썬 기본 Formatter)도 가리기 전 내용을 만들지 못한다."""
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.addFilter(logging_setup.RedactFilter())
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger = logging.getLogger("test.logging.plainformatter")
        logger.handlers[:] = [handler]
        logger.propagate = False
        try:
            raise RuntimeError("upstream said token=abc123")
        except RuntimeError:
            logger.exception("실패")
        self.assertIn("RuntimeError", stream.getvalue())
        self.assertNotIn("abc123", stream.getvalue())

    def test_shape_rules_can_miss(self):
        """모양으로 가리는 규칙은 놓칠 수 있다. 이름 없이 문장에 넣은 비밀번호는 가려지지 않는다.
        그래서 비밀 값은 처음부터 로그에 넘기지 않는 것이 먼저다(문서 12 "가리는 규칙의 한계")."""
        cap = Capture()
        cap.logger.info("사용자가 입력한 값: %s", "hunter2-example")
        self.assertIn("hunter2-example", cap.stream.getvalue())


class Configure(unittest.TestCase):
    def test_configure_does_not_propagate_to_root(self):
        root_stream = io.StringIO()
        root_handler = logging.StreamHandler(root_stream)
        logging.getLogger().addHandler(root_handler)
        stream = io.StringIO()
        saved = {name: (logging.getLogger(name).handlers[:], logging.getLogger(name).level, logging.getLogger(name).propagate)
                 for name in logging_setup.APP_LOGGERS}
        try:
            logging_setup.configure("INFO", stream=stream)
            logging.getLogger("library.payments").info("결제 성공", extra={"payment_id": 1})
            logging.getLogger("library.payments").debug("보이지 않아야 한다")
        finally:
            logging.getLogger().removeHandler(root_handler)
            for name, (handlers, level, propagate) in saved.items():
                logger = logging.getLogger(name)
                logger.handlers[:] = handlers
                logger.setLevel(level)
                logger.propagate = propagate
        self.assertEqual(len(stream.getvalue().splitlines()), 1)
        self.assertEqual(root_stream.getvalue(), "")

    def test_app_adds_redaction_to_bare_handlers(self):
        """실행 설정 없이 누군가 library 로거에 맨 처리기를 달아도, 앱을 만들 때 가리는 필터가 붙는다(12단계 2회차 교차검토)."""
        from layered import main
        logger = logging.getLogger("library")
        stream = io.StringIO()
        bare = logging.StreamHandler(stream)
        saved = (logger.handlers[:], logger.level, logger.propagate)
        logger.handlers[:] = [bare]
        logger.setLevel(logging.INFO)
        logger.propagate = False
        try:
            main.create_app("path")
            logging.getLogger("library.payments").info("값", extra={"password": "hunter2-example"})
        finally:
            logger.handlers[:], logger.level, logger.propagate = saved[0], saved[1], saved[2]
        self.assertTrue(any(isinstance(f, logging_setup.RedactFilter) for f in bare.filters))
        self.assertNotIn("hunter2", stream.getvalue())

    def test_log_config_file_loads(self):
        """서버가 쓰는 dictConfig 파일이 이 모듈의 부품을 그대로 불러오는지(이름이 틀리면 서버가 뜨지 않는다)."""
        import logging.config
        from pathlib import Path
        config = json.loads((Path(__file__).parent / "log_config.json").read_text(encoding="utf-8"))
        names = ["library", "s04_problems", "uvicorn.error", "uvicorn.access", ""]
        saved = {n: (logging.getLogger(n).handlers[:], logging.getLogger(n).level, logging.getLogger(n).propagate) for n in names}
        try:
            logging.config.dictConfig(config)
            handler = logging.getLogger("library").handlers[0]
            self.assertIsInstance(handler.formatter, logging_setup.JsonFormatter)
            self.assertEqual([type(f) for f in handler.filters], [logging_setup.ContextFilter, logging_setup.RedactFilter])
        finally:
            for n, (handlers, level, propagate) in saved.items():
                logger = logging.getLogger(n)
                for h in logger.handlers:
                    if h not in handlers:
                        h.close()
                logger.handlers[:] = handlers
                logger.setLevel(level)
                logger.propagate = propagate


if __name__ == "__main__":
    unittest.main()
