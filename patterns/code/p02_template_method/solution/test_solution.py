import unittest

import step3_pattern as cls
import step3_pythonic as fn


class PatternTest(unittest.TestCase):
    def test_csv_same_as_before(self):
        self.assertEqual(cls.CsvExporter().export(cls.SALES), "월,매출\n1월,120\n2월,80\n3월,150\n합계,350")

    def test_html_keeps_footer(self):
        self.assertTrue(cls.HtmlExporter().export(cls.SALES).endswith("</table>"))

    def test_markdown_added(self):
        self.assertEqual(
            cls.MarkdownExporter().export(cls.SALES),
            "| 월 | 매출 |\n|---|---|\n| 1월 | 120 |\n| 2월 | 80 |\n| 3월 | 150 |\n| 합계 | 350 |",
        )

    def test_base_class_cannot_be_created(self):
        with self.assertRaises(TypeError):
            cls.ReportExporter()


class PythonicTest(unittest.TestCase):
    def test_same_results_as_class_version(self):
        pairs = [
            (fn.CSV, cls.CsvExporter()),
            (fn.HTML, cls.HtmlExporter()),
            (fn.MARKDOWN, cls.MarkdownExporter()),
        ]
        for fmt, exporter in pairs:
            self.assertEqual(fn.export(fn.SALES, fmt), exporter.export(cls.SALES))


if __name__ == "__main__":
    unittest.main()
