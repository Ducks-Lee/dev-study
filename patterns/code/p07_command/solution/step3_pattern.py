"""3단계 풀이: 커맨드 패턴을 클래스로 짠 모양.

요청 하나('글자 붙이기', '끝에서 지우기')를 객체 하나로 만든다. 이 객체가 '커맨드'다.
커맨드는 실행하는 방법(execute)과 되돌리는 방법(undo)을 함께 안다.
요청이 객체가 되었으니 목록에 쌓아 둘 수 있고, 거꾸로 꺼내면 되돌리기가 된다.
2단계 요구사항(되돌리기와 다시 하기)은 History가 커맨드 목록을 관리하는 것으로 해결한다.
"""

from abc import ABC, abstractmethod


class Editor:
    """글을 가지고 있고, 커맨드가 실제로 바꾸는 객체. 패턴 용어로는 '수신자(Receiver)'라고 부른다."""

    def __init__(self) -> None:
        self.text = ""


class Command(ABC):
    @abstractmethod
    def execute(self) -> None: ...

    @abstractmethod
    def undo(self) -> None: ...


class AppendCommand(Command):
    def __init__(self, editor: Editor, words: str) -> None:
        self.editor = editor
        self.words = words

    def execute(self) -> None:
        self.editor.text += self.words

    def undo(self) -> None:
        self.editor.text = self.editor.text[: len(self.editor.text) - len(self.words)]


class DeleteLastCommand(Command):
    def __init__(self, editor: Editor, count: int) -> None:
        self.editor = editor
        self.count = count
        self.deleted = ""  # 되돌릴 때 쓰려고 지운 글자를 기억한다.
        # 그래서 커맨드 객체 하나는 요청 한 번에만 쓴다. 같은 객체를 두 번 run()에 넘기면
        # 두 번째 실행이 기억한 글자를 덮어써서 되돌리기가 틀어진다. 요청마다 새 객체를 만든다.

    def execute(self) -> None:
        if self.count <= 0:
            self.deleted = ""
            return
        self.deleted = self.editor.text[-self.count :]
        self.editor.text = self.editor.text[: -self.count]

    def undo(self) -> None:
        self.editor.text += self.deleted


class History:
    """커맨드를 실행하고 기록하는 쪽. 패턴 용어로는 '호출자(Invoker)'라고 부른다."""

    def __init__(self) -> None:
        self._done: list[Command] = []
        self._undone: list[Command] = []

    def run(self, command: Command) -> None:
        command.execute()
        self._done.append(command)
        self._undone.clear()  # 새 작업을 하면 '다시 하기' 목록은 버린다.

    def undo(self) -> None:
        if self._done:
            command = self._done.pop()
            command.undo()
            self._undone.append(command)

    def redo(self) -> None:
        if self._undone:
            command = self._undone.pop()
            command.execute()
            self._done.append(command)


if __name__ == "__main__":
    editor, history = Editor(), History()
    history.run(AppendCommand(editor, "안녕하세요"))
    history.run(AppendCommand(editor, " 반갑습니다"))
    history.run(DeleteLastCommand(editor, 3))
    print("지금:", repr(editor.text))
    history.undo()
    print("되돌리기 1번:", repr(editor.text))
    history.undo()
    print("되돌리기 2번:", repr(editor.text))
    history.redo()
    print("다시 하기:", repr(editor.text))
