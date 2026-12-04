"""실험 3a의 Python 판. list를 상속해 append를 세면, CPython의 extend는 append를 부르지 않아서 덜 센다(Java와 반대 방향)."""


class CountingList(list):
    def __init__(self):
        super().__init__()
        self.added = 0

    def append(self, x):
        self.added += 1
        super().append(x)


books = CountingList()
books.extend(["자바의 정석", "토비의 스프링", "이펙티브 자바"])
print("list 상속, append만 셈: extend(3권) 뒤 센 횟수 =", books.added, ", 실제 길이 =", len(books))
books += ["클린 코드"]
print("+= 1권 뒤 센 횟수 =", books.added, ", 실제 길이 =", len(books))
