"""의존 방향 검사 도구. 표준 라이브러리만 쓴다.

폴더 안의 .py 파일에서 import 문을 읽고, 규칙 파일(deps_rules.json)을 어긴 곳을 찾는다.

사용법 (architecture 폴더에서)
    python tools/check_deps.py code/s03_ports_adapters/start
    python tools/check_deps.py 폴더 --rules 규칙파일.json

규칙 파일 모양
    {
      "layers": ["domain", "application", "infrastructure", "presentation"],
      "forbidden": {"domain": ["application", "json"]},
      "modules": {"names": ["orders", "payments"], "public": ["api"]}
    }

- layers: 계층 이름. 폴더 바로 아래의 같은 이름 폴더가 그 계층이다.
- forbidden: 계층마다 import하면 안 되는 이름. "application"은 application과
  application.order_service 같은 그 아래 이름을 모두 막는다. json 같은 표준 라이브러리도 쓸 수 있다.
- modules: 업무 영역 모듈 이름과 공개 창구 이름. 한 모듈은 다른 모듈의 공개 창구
  (예: payments.api)만 import할 수 있다.

이름이 test_ 로 시작하는 파일, 계층과 모듈 어디에도 속하지 않는 파일(예: main.py)은 검사하지 않는다.
위반이 있으면 종료 코드 1, 없으면 0, 검사할 폴더가 없으면 2를 돌려준다.
"""

import argparse
import ast
import json
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Violation:
    file: str
    line: int
    target: str
    reason: str

    def __str__(self) -> str:
        return f"{self.file}:{self.line}  {self.target}  ({self.reason})"


@dataclass(frozen=True)
class Report:
    checked_files: int
    violations: list


def _matches(target: str, prefix: str) -> bool:
    return target == prefix or target.startswith(prefix + ".")


def import_targets(source: str, package_parts: list[str]) -> list[tuple[int, str]]:
    """파이썬 코드에서 (줄 번호, import한 이름) 목록을 뽑는다.

    from a.b import c 는 a.b.c 로 본다. c가 모듈이든 그 안의 이름이든 접두어 비교에는 같다.
    from . import x 같은 상대 import는 파일이 있는 패키지를 기준으로 절대 이름으로 바꾼다.
    """
    targets = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                targets.append((node.lineno, alias.name))
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                keep = len(package_parts) - (node.level - 1)
                base_parts = package_parts[:max(keep, 0)]
                base = ".".join(base_parts + ([node.module] if node.module else []))
            else:
                base = node.module or ""
            for alias in node.names:
                if alias.name == "*":
                    targets.append((node.lineno, base))
                else:
                    targets.append((node.lineno, f"{base}.{alias.name}" if base else alias.name))
    return targets


def check(folder: Path, rules: dict) -> Report:
    layers = set(rules.get("layers", []))
    forbidden = rules.get("forbidden", {})
    module_rule = rules.get("modules", {})
    modules = set(module_rule.get("names", []))
    public_names = module_rule.get("public", ["api"])

    violations = []
    checked = 0
    for path in sorted(folder.rglob("*.py")):
        relative = path.relative_to(folder)
        if "__pycache__" in relative.parts or path.name.startswith("test_"):
            continue
        top = relative.parts[0] if len(relative.parts) > 1 else None
        layer = top if top in layers else None
        module = top if top in modules else None
        if layer is None and module is None:
            continue
        checked += 1

        package_parts = list(relative.parts[:-1])
        shown = relative.as_posix()
        # utf-8-sig: Windows 메모장이 파일 앞에 붙이는 표시(BOM)가 있어도 읽는다.
        for line, target in import_targets(path.read_text(encoding="utf-8-sig"), package_parts):
            if layer is not None:
                for prefix in forbidden.get(layer, []):
                    if _matches(target, prefix):
                        reason = f"{layer} 계층은 {prefix}를 import하면 안 됨"
                        violations.append(Violation(shown, line, target, reason))
                        break
            if module is not None:
                other = target.split(".")[0]
                if other in modules and other != module:
                    allowed = [f"{other}.{name}" for name in public_names]
                    if not any(_matches(target, prefix) for prefix in allowed):
                        reason = f"{module} 모듈은 {other} 모듈의 공개 창구({', '.join(allowed)})만 쓸 수 있음"
                        violations.append(Violation(shown, line, target, reason))
    return Report(checked, violations)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="의존 방향 검사")
    parser.add_argument("folder", help="검사할 폴더")
    parser.add_argument("--rules", help="규칙 파일. 없으면 폴더 안의 deps_rules.json")
    args = parser.parse_args(argv)

    folder = Path(args.folder)
    if not folder.is_dir():
        print(f"폴더가 없습니다: {folder.as_posix()}")
        return 2
    rules_path = Path(args.rules) if args.rules else folder / "deps_rules.json"
    rules = json.loads(rules_path.read_text(encoding="utf-8"))
    report = check(folder, rules)

    print(f"검사한 폴더: {folder.as_posix()}")
    print(f"규칙 파일: {rules_path.as_posix()}")
    print(f"계층이나 모듈에 속한 파일: {report.checked_files}개")
    if report.checked_files == 0:
        print("규칙이 정한 계층이나 모듈 폴더가 없어서 검사할 파일이 없습니다.")
    print(f"위반: {len(report.violations)}개")
    for violation in report.violations:
        print(f"  {violation}")
    return 1 if report.violations else 0


if __name__ == "__main__":
    sys.exit(main())
