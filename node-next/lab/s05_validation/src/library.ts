// 도서 대여 규칙(도메인 계층). HTTP도 Zod도 모른다.
// 4단계 library.ts에 "누가 며칠 빌리는가"를 더했다. 남은 권수가 0이면 대여할 수 없다는 업무 규칙은 여기에만 둔다.
// 저장은 메모리 배열로 한다. 실제 DB는 6단계에서 붙인다.

export type Book = { id: number; title: string; stock: number };

export type RentCommand = { bookId: number; memberId: string; days: number };

export type Rental = { bookId: number; memberId: string; days: number };

export type RentResult =
  | { kind: "rented"; rental: Rental; book: Book }
  | { kind: "not_found" }
  | { kind: "out_of_stock" };

export const SAMPLE_BOOKS: readonly Book[] = [
  { id: 1, title: "객체지향의 사실과 오해", stock: 2 },
  { id: 2, title: "데이터 중심 애플리케이션 설계", stock: 0 },
  { id: 3, title: "HTTP 완벽 가이드", stock: 1 },
];

export class Library {
  private readonly books: Book[];

  constructor(books: readonly Book[] = SAMPLE_BOOKS) {
    this.books = books.map((b) => ({ ...b }));
  }

  list(): Book[] {
    return this.books.map((b) => ({ ...b }));
  }

  find(id: number): Book | undefined {
    const b = this.books.find((x) => x.id === id);
    return b ? { ...b } : undefined;
  }

  // 이 함수가 어느 입구에서 불려도 지키는 규칙은 "책이 있다"와 "남은 권수가 1 이상이다" 두 가지뿐이다.
  // 회원 번호 형식과 대여 기간 1–30일은 HTTP 입력 계약(src/schemas.ts)이다. 다른 입구(일괄 작업 등)는 검사한 값을 넘긴다는 전제다.
  // 확인과 변경을 await 없이 한 번에 한다. 그래서 같은 이벤트 루프 안에서는 두 요청이 사이에 끼어들 수 없다.
  // 이것은 같은 Library 객체를 한 프로세스 안에서 부를 때만 맞다. 서버가 여러 대이거나 DB를 쓰면
  // 조건을 붙인 UPDATE 한 문장이나 잠금으로 같은 일을 해야 한다. 6단계에서 다룬다.
  rent(cmd: RentCommand): RentResult {
    const b = this.books.find((x) => x.id === cmd.bookId);
    if (!b) return { kind: "not_found" };
    if (b.stock <= 0) return { kind: "out_of_stock" };
    b.stock -= 1;
    return { kind: "rented", rental: { ...cmd }, book: { ...b } };
  }
}
