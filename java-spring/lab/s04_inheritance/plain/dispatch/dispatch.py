"""실험 1의 Python 판. 같은 이름의 메서드를 두 번 쓰면 뒤의 것이 앞의 것을 덮고, 속성 찾기는 늘 실제 객체부터 한다."""


class Policy:
    label = "부모 속성"

    def describe(self):
        return "Policy.describe"

    def __secret(self):            # 밑줄 두 개: 이름이 _Policy__secret 으로 바뀐다
        return "Policy.__secret"

    def call_secret(self):
        return self.__secret()


class Premium(Policy):
    label = "자식 속성"

    def describe(self):
        return "Premium.describe"

    def __secret(self):            # _Premium__secret 이 된다. 부모 것을 덮지 않는다
        return "Premium.__secret"


def pick(p: Policy):
    return "pick(Policy)"


def pick(p: Premium):              # noqa: F811  같은 이름으로 다시 정의하면 앞의 함수는 사라진다
    return "pick(Premium)"


p: Policy = Premium()
print("a. p.describe()       =", p.describe())
print("b. pick(Policy())     =", pick(Policy()), "(타입 표시는 고르는 데 쓰이지 않는다)")
print("c. p.label            =", p.label)
print("e. p.call_secret()    =", p.call_secret())
try:
    print("f. 형 변환 없음. Policy()에 Premium 메서드가 없으니 부르면", Policy().not_there())
except AttributeError as e:
    print("f. AttributeError:", e)
