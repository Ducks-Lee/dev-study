"""24단계 경보 규칙 시험: Prometheus 의 promtool 로 규칙 파일을 실제로 계산해 본다(promtool/rules_test.yml).

나쁜 비율 > 7.2% 경계, 5분 요청 >= 100 조건, 지속 조건(for)을 확인한다. promtool 은 묶음과 같은 판의 prom/prometheus 이미지 안에서
돌린다(이 컴퓨터에 따로 설치하지 않는다). 이미지가 없으면 건너뛴다(내려받지 않는다).
"""

import pathlib
import shutil
import subprocess
import unittest

HERE = pathlib.Path(__file__).parent
IMAGE = "prom/prometheus@sha256:49214755b6153f90a597adcbff0252cc61069f8ab69ce8411285cd4a560e8038"   # split/compose.yml 과 같은 판


def image_ready() -> bool:
    if shutil.which("docker") is None:
        return False
    return subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True).returncode == 0


@unittest.skipUnless(image_ready(), "prom/prometheus 이미지가 없다(split/compose.yml 의 Prometheus 를 한 번 띄우면 생긴다)")
class PromtoolRules(unittest.TestCase):
    def test_rules_pass_promtool(self):
        rules = (HERE / "split" / "observe-config").resolve()
        tests = (HERE / "promtool").resolve()
        out = subprocess.run(["docker", "run", "--rm", "--entrypoint", "promtool",
                              "-v", f"{rules}:/rules:ro", "-v", f"{tests}:/tests:ro",
                              IMAGE, "test", "rules", "/tests/rules_test.yml"],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("SUCCESS", out.stdout + out.stderr)


if __name__ == "__main__":
    unittest.main()
