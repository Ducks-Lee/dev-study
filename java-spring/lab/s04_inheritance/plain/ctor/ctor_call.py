"""실험 4의 Python 판. __init__ 안에서 자식이 다시 정의한 메서드를 부르면 자식 속성이 아직 없다."""


class Policy:
    def __init__(self):
        self.summary = self.describe()

    def describe(self):
        return "Policy"


class StudentPolicy(Policy):
    limit = 3                       # 클래스 속성은 이미 있다

    def __init__(self, school):
        super().__init__()          # 여기서 describe()가 불린다
        self.school = school

    def describe(self):
        return f"학교={self.school}, 한도={self.limit}"


try:
    StudentPolicy("한국대")
except AttributeError as e:
    print("AttributeError:", e)
