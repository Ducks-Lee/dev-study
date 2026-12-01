"""계층 의존 방향 시험: 파일이 불러오는(import) 모듈을 읽어, 금지된 방향이 없는지 본다."""
import ast
import unittest
from pathlib import Path

LIB = Path(__file__).resolve().parent / "library"
DOMAIN = {"domain", "ports"}
APPLICATION = {"services"}
PRESENTATION = {"rest_api", "graphql_api", "grpc_api", "auth_header"}
INFRASTRUCTURE = {"memory_repo", "pg_repo", "tokens", "clock", "seed", "config"}
FRAMEWORKS = {"fastapi", "starlette", "strawberry", "graphql", "grpc", "google", "psycopg", "psycopg_pool", "jwt"}


def imports(module: str) -> set[str]:
    tree = ast.parse((LIB / f"{module}.py").read_text(encoding="utf-8"))
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            found.add(node.module.split(".")[0] if node.level == 0 else (node.module or "").split(".")[0])
            if node.level and not node.module:
                found.update(a.name for a in node.names)
        elif isinstance(node, ast.Import):
            found.update(a.name.split(".")[0] for a in node.names)
    return found


class Layers(unittest.TestCase):
    def test_domain_imports_nothing_of_ours_or_frameworks(self):
        for m in DOMAIN:
            with self.subTest(m=m):
                self.assertFalse(imports(m) & (APPLICATION | PRESENTATION | INFRASTRUCTURE | FRAMEWORKS), imports(m))

    def test_application_uses_only_domain(self):
        self.assertFalse(imports("services") & (PRESENTATION | INFRASTRUCTURE | FRAMEWORKS), imports("services"))

    def test_presentation_does_not_import_infrastructure(self):
        for m in PRESENTATION:
            with self.subTest(m=m):
                self.assertFalse(imports(m) & INFRASTRUCTURE, imports(m))

    def test_presentation_styles_are_independent(self):
        styles = {"rest_api", "graphql_api", "grpc_api"}
        for m in styles:
            with self.subTest(m=m):
                self.assertFalse(imports(m) & (styles - {m}), imports(m))


if __name__ == "__main__":
    unittest.main()
