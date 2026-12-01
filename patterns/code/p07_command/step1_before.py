"""1단계: 패턴 없이 짠 코드.

간단한 글 편집기다. 글자 붙이기와 끝에서 글자 지우기를 할 수 있다.
요청이 오면 그 자리에서 바로 글을 바꾸고 끝난다. 무엇을 했는지 남지 않는다.
"""


class Editor:
    def __init__(self) -> None:
        self.text = ""

    def append(self, words: str) -> None:
        self.text += words

    def delete_last(self, count: int) -> None:
        self.text = self.text[:-count] if count > 0 else self.text


if __name__ == "__main__":
    editor = Editor()
    editor.append("안녕하세요")
    editor.append(" 반갑습니다")
    editor.delete_last(3)
    print(repr(editor.text))
