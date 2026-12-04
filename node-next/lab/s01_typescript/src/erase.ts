// 실험 3: 타입은 실행할 때 사라진다.
// 밖에서 들어온 JSON은 타입을 지키지 않아도 그대로 통과한다.
import type { Book } from "./book.ts";

export function parseBook(json: string): Book {
  // JSON.parse의 결과는 any다. 그래서 Book이라고 적어도 tsc는 아무것도 확인하지 않는다.
  return JSON.parse(json) as Book;
}

export function stockAfterReturn(book: Book): number {
  // 반납하면 한 권 늘어난다.
  return book.stock + 1;
}
