import unittest

import step3_pattern as cls
import step3_pythonic as fn


class PatternTest(unittest.TestCase):
    def setUp(self):
        self.editor, self.history = cls.Editor(), cls.History()
        self.history.run(cls.AppendCommand(self.editor, "안녕하세요"))
        self.history.run(cls.AppendCommand(self.editor, " 반갑습니다"))
        self.history.run(cls.DeleteLastCommand(self.editor, 3))

    def test_same_result_as_before(self):
        self.assertEqual(self.editor.text, "안녕하세요 반갑")

    def test_undo_in_reverse_order(self):
        self.history.undo()
        self.assertEqual(self.editor.text, "안녕하세요 반갑습니다")
        self.history.undo()
        self.assertEqual(self.editor.text, "안녕하세요")
        self.history.undo()
        self.history.undo()  # 더 되돌릴 것이 없어도 오류가 나지 않는다.
        self.assertEqual(self.editor.text, "")

    def test_redo_and_new_work_clears_redo(self):
        self.history.undo()
        self.history.redo()
        self.assertEqual(self.editor.text, "안녕하세요 반갑")
        self.history.undo()
        self.history.run(cls.AppendCommand(self.editor, "!"))
        self.history.redo()  # 새 작업 뒤에는 다시 할 것이 없다.
        self.assertEqual(self.editor.text, "안녕하세요 반갑습니다!")

    def test_delete_more_than_text(self):
        editor, history = cls.Editor(), cls.History()
        history.run(cls.AppendCommand(editor, "가나"))
        history.run(cls.DeleteLastCommand(editor, 5))
        self.assertEqual(editor.text, "")
        history.undo()
        self.assertEqual(editor.text, "가나")


class PythonicTest(unittest.TestCase):
    def test_same_behavior_as_class_version(self):
        editor = fn.Editor()
        editor.append("안녕하세요")
        editor.append(" 반갑습니다")
        editor.delete_last(3)
        self.assertEqual(editor.text, "안녕하세요 반갑")
        editor.undo()
        editor.undo()
        self.assertEqual(editor.text, "안녕하세요")
        editor.redo()
        self.assertEqual(editor.text, "안녕하세요 반갑습니다")

    def test_delete_zero_and_undo(self):
        editor = fn.Editor()
        editor.append("가나")
        editor.delete_last(0)
        editor.undo()
        self.assertEqual(editor.text, "가나")


if __name__ == "__main__":
    unittest.main()
