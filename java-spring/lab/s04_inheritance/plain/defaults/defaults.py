"""실험 6의 Python 판. 두 부모가 같은 메서드를 가지면 오류 없이 MRO(메서드 찾는 순서)의 앞쪽이 이긴다."""


class Notifier:
    def channel(self):
        return "메일"


class Messenger:
    def channel(self):
        return "문자"


class Both(Notifier, Messenger):
    pass


class Both2(Messenger, Notifier):
    pass


print("Both(Notifier, Messenger).channel() =", Both().channel())
print("Both2(Messenger, Notifier).channel() =", Both2().channel())
print("Both의 찾는 순서 =", [c.__name__ for c in Both.__mro__])
