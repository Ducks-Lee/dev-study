"""의존 방향 검사 도구 테스트. tools 폴더에서 python -m unittest -v 로 실행한다."""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from check_deps import check, import_targets, main

LAYER_RULES = {
    "layers": ["domain", "application", "infrastructure"],
    "forbidden": {
        "domain": ["application", "infrastructure", "json"],
        "application": ["infrastructure"],
    },
}

MODULE_RULES = {"modules": {"names": ["orders", "payments"], "public": ["api"]}}


class CheckDepsTest(unittest.TestCase):
    def setUp(self):
        self.folder_holder = tempfile.TemporaryDirectory()
        self.folder = Path(self.folder_holder.name)

    def tearDown(self):
        self.folder_holder.cleanup()

    def write(self, relative: str, text: str) -> None:
        path = self.folder / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_layer_violation_is_found(self):
        self.write("domain/order.py", "import json\n")
        self.write("application/service.py", "from infrastructure.repo import Repo\nfrom domain.order import X\n")
        report = check(self.folder, LAYER_RULES)
        self.assertEqual(report.checked_files, 2)
        self.assertEqual(sorted((v.file, v.target) for v in report.violations), [
            ("application/service.py", "infrastructure.repo.Repo"),
            ("domain/order.py", "json"),
        ])

    def test_allowed_direction_has_no_violation(self):
        self.write("infrastructure/repo.py", "from domain.order import Order\n")
        self.write("application/service.py", "from domain import order\n")
        self.assertEqual(check(self.folder, LAYER_RULES).violations, [])

    def test_prefix_does_not_match_similar_name(self):
        # "json" 규칙이 jsonschema 같은 다른 이름까지 막으면 안 된다.
        self.write("domain/order.py", "import jsonschema\n")
        self.assertEqual(check(self.folder, LAYER_RULES).violations, [])

    def test_relative_import_is_resolved(self):
        self.write("application/service.py", "from ..infrastructure import repo\n")
        report = check(self.folder, LAYER_RULES)
        self.assertEqual([v.target for v in report.violations], ["infrastructure.repo"])

    def test_module_may_use_only_public_api(self):
        self.write("orders/service.py",
                   "from payments.api import PaymentsApi\nfrom payments import api\nfrom payments.service import X\n")
        report = check(self.folder, MODULE_RULES)
        self.assertEqual([(v.line, v.target) for v in report.violations], [(3, "payments.service.X")])

    def test_module_may_use_its_own_internals(self):
        self.write("orders/service.py", "from orders.domain import Order\nfrom .repository import Repo\n")
        self.assertEqual(check(self.folder, MODULE_RULES).violations, [])

    def test_tests_and_files_outside_layers_are_skipped(self):
        self.write("main.py", "from infrastructure.repo import Repo\n")
        self.write("application/test_service.py", "from infrastructure.repo import Repo\n")
        report = check(self.folder, LAYER_RULES)
        self.assertEqual((report.checked_files, report.violations), (0, []))

    def test_file_with_bom_is_read(self):
        path = self.folder / "domain/order.py"
        path.parent.mkdir(parents=True)
        path.write_text("import json\n", encoding="utf-8-sig")
        self.assertEqual([v.target for v in check(self.folder, LAYER_RULES).violations], ["json"])

    def test_missing_folder_returns_2(self):
        rules = self.folder / "rules.json"
        rules.write_text("{}", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            code = main([str(self.folder / "nope"), "--rules", str(rules)])
        self.assertEqual(code, 2)

    def test_import_targets_reads_line_numbers(self):
        self.assertEqual(import_targets("import os\n\nfrom a.b import c, d\n", []),
                         [(1, "os"), (3, "a.b.c"), (3, "a.b.d")])


if __name__ == "__main__":
    unittest.main()
