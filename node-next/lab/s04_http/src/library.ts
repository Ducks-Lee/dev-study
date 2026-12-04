// 도서 대여 규칙(도메인 계층). HTTP를 모른다. 세 가지 서버(node:http, Express, Fastify)가 이 파일을 똑같이 쓴다.
// 저장은 메모리 배열로 한다. 실제 DB는 6단계에서 붙인다.

export type Book = { id: number; title: string; stock: number };

export type RentResult =
  | { kind: "rented"; book: Book }
  | { kind: "not_found" }
  | { kind: "out_of_stock" };

export const SAMPLE_BOOKS: readonly Book[] = [
  { id: 1, title: "객체지향의 사실과 오해", stock: 2 },
  { id: 2, title: "데이터 중심 애플리케이션 설계", stock: 0 },
  { id: 3, title: "HTTP 완벽 가이드", stock: 5 },
];

export class Library {
  private readonly books: Book[];

  constructor(books: readonly Book[] = SAMPLE_BOOKS) {
    // 바깥 배열을 고치지 않도록 복사해 둔다(시험마다 새 상태로 시작).
    this.books = books.map((b) => ({ ...b }));
  }

  list(): Book[] {
    return this.books.map((b) => ({ ...b }));
  }

  find(id: number): Book | undefined {
    const b = this.books.find((x) => x.id === id);
    return b ? { ...b } : undefined;
  }

  rent(id: number): RentResult {
    const b = this.books.find((x) => x.id === id);
    if (!b) return { kind: "not_found" };
    if (b.stock <= 0) return { kind: "out_of_stock" };
    b.stock -= 1;
    return { kind: "rented", book: { ...b } };
  }
}

// 대여 결과 종류를 HTTP 상태 코드로 바꾸는 표. 세 서버가 같은 표를 써서 응답이 같아지게 한다.
// (표현 계층의 일이지만, 세 서버가 모두 써서 여기 둔다. 도메인 함수는 이 표를 쓰지 않는다.)
export const RENT_STATUS: Record<RentResult["kind"], number> = {
  rented: 201,
  not_found: 404,
  out_of_stock: 409,
};
