// 1단계 시험. node:test로 돌린다(Vitest는 7단계에서 다룬다).
// 실행: npm test (tsc로 src와 test를 먼저 타입 검사한 뒤 node --test로 실행한다)
import assert from "node:assert/strict";
import { test } from "node:test";

import { books, findBook } from "../src/book.ts";
import { parseBook, stockAfterReturn } from "../src/erase.ts";
import { MemoryRepository, message, rent } from "../src/rental.ts";

// rent는 대여할 수 있는지 판단해 결과만 돌려준다. 남은 권수를 줄이는 일은 아직 하지 않는다(6단계 DB에서 다룸).
test("남은 권수가 있고 한도 안이면 ok 결과를 돌려준다", () => {
  assert.deepEqual(rent(books[0], 0), { kind: "ok", rentalId: 101, dueDate: "2026-12-19" });
});

test("남은 권수가 0이면 out_of_stock", () => {
  assert.deepEqual(rent(books[1], 0), { kind: "out_of_stock", bookId: 2 });
});

test("한도를 넘으면 남은 권수보다 먼저 한도를 알려 준다", () => {
  assert.deepEqual(rent(books[1], 3), { kind: "limit_exceeded", current: 3, max: 3 });
});

test("결과 종류 세 가지마다 맞는 메시지를 만든다", () => {
  assert.equal(message({ kind: "ok", rentalId: 101, dueDate: "2026-12-19" }), "대여 번호 101, 반납 기한 2026-12-19");
  assert.equal(message({ kind: "out_of_stock", bookId: 2 }), "2번 책은 남은 권수가 없다");
  assert.equal(message({ kind: "limit_exceeded", current: 3, max: 3 }), "이미 3권 빌렸다(최대 3권)");
});

test("never 검사는 실행 중에는 아무것도 막지 않는다: 선언에 없는 종류가 들어오면 그대로 돌려준다", () => {
  const outside = JSON.parse('{"kind":"overdue","days":1}');
  assert.deepEqual(message(outside), { kind: "overdue", days: 1 });
});

test("없는 책은 undefined로 돌아온다", () => {
  assert.equal(findBook(99), undefined);
});

test("제네릭 저장소는 넣은 타입 그대로 돌려준다", () => {
  const repo = new MemoryRepository<{ id: number; name: string }>();
  repo.save({ id: 1, name: "회원" });
  assert.equal(repo.findById(1)?.name, "회원");
  assert.equal(repo.findById(2), undefined);
});

test("타입은 실행 때 확인되지 않는다: 글자 stock은 더하기가 이어 붙이기가 된다", () => {
  const book = parseBook('{"id":1,"title":"t","stock":"2"}');
  assert.equal(typeof book.stock, "string");
  assert.equal(stockAfterReturn(book), "21" as unknown as number);
});
