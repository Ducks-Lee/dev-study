// 나쁜 예: 업무 규칙(남은 권수가 0이면 대여 불가)을 검증 스키마에 넣고, 도메인은 "이미 검사했다"고 믿는 설계.
// 실험 4에서 바른 설계(src/app.ts + src/library.ts)와 비교한다. 실제 코드에서 쓰지 않는다.
import { z } from "zod";

import type { Book, RentCommand } from "./library.ts";

// 도메인 쪽: 남은 권수를 확인하지 않고 줄이기만 한다.
export class TrustingLibrary {
  readonly books: Book[];
  constructor(books: readonly Book[]) {
    this.books = books.map((b) => ({ ...b }));
  }
  // DB에서 책을 읽는 일을 흉내 낸다(기다리는 동안 다른 요청이 끼어들 수 있다).
  async load(id: number, waitMs: number): Promise<Book | undefined> {
    await new Promise((r) => setTimeout(r, waitMs));
    const b = this.books.find((x) => x.id === id);
    return b ? { ...b } : undefined;
  }
  async rent(cmd: RentCommand, waitMs: number): Promise<void> {
    await new Promise((r) => setTimeout(r, waitMs));
    const b = this.books.find((x) => x.id === cmd.bookId);
    if (b) b.stock -= 1;
  }
}

// 표현 쪽: 스키마가 저장소를 읽어 업무 규칙까지 검사한다(비동기 refine).
export function mixedRentBody(lib: TrustingLibrary, waitMs: number) {
  return z
    .strictObject({ bookId: z.int().min(1), memberId: z.string().regex(/^M[0-9]{4}$/), days: z.int().min(1).max(30).default(14) })
    .refine(async (v) => {
      const b = await lib.load(v.bookId, waitMs);
      return b !== undefined && b.stock > 0;
    }, { message: "남은 권수가 없습니다", path: ["bookId"] });
}

// 같은 저장소를 쓰는 두 번째 입구: 밤마다 도는 일괄 등록 작업. HTTP를 거치지 않으므로 스키마를 지나지 않는다.
export async function importRentals(lib: TrustingLibrary, cmds: readonly RentCommand[]): Promise<void> {
  for (const c of cmds) await lib.rent(c, 0);
}
