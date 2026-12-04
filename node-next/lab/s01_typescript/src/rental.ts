// 실험 4: 유니온과 좁히기, 제네릭.
import type { Book } from "./book.ts";

// 대여 결과는 셋 중 하나다. kind 값으로 어느 쪽인지 구분한다(구분 필드가 있는 유니온).
export type RentalResult =
  | { kind: "ok"; rentalId: number; dueDate: string }
  | { kind: "out_of_stock"; bookId: number }
  | { kind: "limit_exceeded"; current: number; max: number };

export function rent(book: Book, current: number, max = 3): RentalResult {
  if (current >= max) return { kind: "limit_exceeded", current, max };
  if (book.stock <= 0) return { kind: "out_of_stock", bookId: book.id };
  return { kind: "ok", rentalId: 100 + book.id, dueDate: "2026-12-19" };
}

// switch로 kind를 확인하면, 각 칸 안에서 TypeScript가 타입을 좁혀 준다.
export function message(r: RentalResult): string {
  switch (r.kind) {
    case "ok":
      return `대여 번호 ${r.rentalId}, 반납 기한 ${r.dueDate}`;
    case "out_of_stock":
      return `${r.bookId}번 책은 남은 권수가 없다`;
    case "limit_exceeded":
      return `이미 ${r.current}권 빌렸다(최대 ${r.max}권)`;
    default: {
      // 새 kind가 생겼는데 위에서 처리하지 않으면 여기서 컴파일 오류가 난다.
      const unreachable: never = r;
      return unreachable;
    }
  }
}

// 제네릭: 어떤 항목이든 id로 찾는 저장소. T는 id 필드만 있으면 된다.
export class MemoryRepository<T extends { id: number }> {
  private readonly items = new Map<number, T>();

  save(item: T): T {
    this.items.set(item.id, item);
    return item;
  }

  findById(id: number): T | undefined {
    return this.items.get(id);
  }
}
