"""3단계 풀이: Python답게 짠 모양.

커맨드가 '실행 함수와 되돌리기 함수 한 쌍'이라면 클래스 대신 함수 두 개를 묶어 기록해도 된다.
클로저(바깥 변수를 기억하는 안쪽 함수)가 커맨드 객체의 필드 역할을 한다.
되돌리기와 다시 하기 동작은 클래스 버전과 같다.
"""

from collections.abc import Callable

Action = Callable[[], None]


class Editor:
    def __init__(self) -> None:
        self.text = ""
        self._done: list[tuple[Action, Action]] = []
        self._undone: list[tuple[Action, Action]] = []

    def _run(self, do: Action, undo: Action) -> None:
        do()
        self._done.append((do, undo))
        self._undone.clear()

    def append(self, words: str) -> None:
        def do() -> None:
            self.text += words

        def undo() -> None:
            self.text = self.text[: len(self.text) - len(words)]

        self._run(do, undo)

    def delete_last(self, count: int) -> None:
        deleted = self.text[-count:] if count > 0 else ""

        def do() -> None:
            if deleted:
                self.text = self.text[: -len(deleted)]

        def undo() -> None:
            self.text += deleted

        self._run(do, undo)

    def undo(self) -> None:
        if self._done:
            pair = self._done.pop()
            pair[1]()
            self._undone.append(pair)

    def redo(self) -> None:
        if self._undone:
            pair = self._undone.pop()
            pair[0]()
            self._done.append(pair)


if __name__ == "__main__":
    editor = Editor()
    editor.append("안녕하세요")
    editor.delete_last(2)
    editor.undo()
    print(repr(editor.text))
