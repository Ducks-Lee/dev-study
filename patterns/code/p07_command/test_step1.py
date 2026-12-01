"""1단계 코드 테스트.

되돌리기 기능을 추가해도 이 테스트는 그대로 통과해야 한다.
"""

import unittest

from step1_before import Editor


class Step1Test(unittest.TestCase):
    def test_append_and_delete(self):
        editor = Editor()
        editor.append("안녕하세요")
        editor.append(" 반갑습니다")
        editor.delete_last(3)
        self.assertEqual(editor.text, "안녕하세요 반갑")

    def test_delete_zero_does_nothing(self):
        editor = Editor()
        editor.append("가나")
        editor.delete_last(0)
        self.assertEqual(editor.text, "가나")


if __name__ == "__main__":
    unittest.main()
