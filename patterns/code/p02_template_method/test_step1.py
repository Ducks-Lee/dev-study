"""1단계 코드 테스트.

새 형식을 추가해도 이 테스트는 그대로 통과해야 한다.
"""

import unittest

from step1_before import SALES, export_csv, export_html


class Step1Test(unittest.TestCase):
    def test_csv(self):
        self.assertEqual(export_csv(SALES), "월,매출\n1월,120\n2월,80\n3월,150\n합계,350")

    def test_html_has_total_row(self):
        result = export_html(SALES)
        self.assertTrue(result.startswith("<table>"))
        self.assertIn("<tr><td>합계</td><td>350</td></tr>", result)
        self.assertTrue(result.endswith("</table>"))


if __name__ == "__main__":
    unittest.main()
