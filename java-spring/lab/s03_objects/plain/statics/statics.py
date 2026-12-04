"""실험 5의 Python 쪽: 클래스 속성과 객체 속성."""


class Numbers:
    last = 0                 # 클래스 속성(모든 객체가 함께 봄)

    def next(self):
        self.last += 1       # 읽기는 클래스 속성에서, 쓰기는 이 객체에 새 속성을 만든다
        return self.last


class Shelf:
    books = []               # 고칠 수 있는 목록을 클래스 속성으로 둠

    def add(self, title):
        self.books.append(title)


def main():
    gangnam, mapo = Numbers(), Numbers()
    gangnam.next()
    gangnam.next()
    print(f"클래스 속성 int에 self.last += 1: 마포의 첫 번호 {mapo.next()}, 클래스 속성 Numbers.last는 {Numbers.last}")

    a, b = Shelf(), Shelf()
    a.add("Effective Java")
    print(f"클래스 속성 list에 append: 다른 객체 b의 책 수 {len(b.books)}")


if __name__ == "__main__":
    main()
