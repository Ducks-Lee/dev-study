// 도서 대여 예제에서 함께 쓰는 타입.
export interface Book {
  id: number;
  title: string;
  stock: number; // 빌릴 수 있는 권수
}

// 책 목록. 실험마다 같은 데이터를 쓴다.
export const books: Book[] = [
  { id: 1, title: "객체지향의 사실과 오해", stock: 2 },
  { id: 2, title: "데이터 중심 애플리케이션 설계", stock: 0 },
];

// 찾지 못하면 undefined를 돌려준다. Java라면 null이나 Optional을 돌려줄 자리다.
export function findBook(id: number): Book | undefined {
  return books.find((b) => b.id === id);
}
