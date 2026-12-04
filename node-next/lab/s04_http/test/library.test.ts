// 도메인과 손 검증 시험. HTTP 없이 돈다.
import { test } from "node:test";
import assert from "node:assert/strict";
import { Library } from "../src/library.ts";
import { parseBookId, readRentInput } from "../src/http-shared.ts";

test("대여하면 남은 권수가 하나 줄고, 0권이면 out_of_stock, 없는 책이면 not_found", () => {
  const lib = new Library([{ id: 1, title: "a", stock: 1 }]);
  assert.deepEqual(lib.rent(1), { kind: "rented", book: { id: 1, title: "a", stock: 0 } });
  assert.deepEqual(lib.rent(1), { kind: "out_of_stock" });
  assert.deepEqual(lib.rent(9), { kind: "not_found" });
});

test("list와 find는 복사본을 돌려줘서 밖에서 고쳐도 저장된 값이 바뀌지 않는다", () => {
  const lib = new Library([{ id: 1, title: "a", stock: 1 }]);
  lib.list()[0]!.stock = 99;
  lib.find(1)!.stock = 99;
  assert.equal(lib.find(1)!.stock, 1);
});

test("책 번호는 1 이상의 정수 글자만 받는다", () => {
  assert.equal(parseBookId("12"), 12);
  for (const bad of ["0", "-1", "1.5", "1abc", "", "01", "9999999999"]) assert.equal(parseBookId(bad), undefined, bad);
});

test("대여 본문은 bookId가 1 이상의 정수인 객체만 받는다(글자 \"1\"은 거절)", () => {
  assert.deepEqual(readRentInput({ bookId: 3 }), { bookId: 3 });
  for (const bad of [null, [], "x", {}, { bookId: "1" }, { bookId: 0 }, { bookId: 1.5 }]) {
    assert.ok("error" in readRentInput(bad), JSON.stringify(bad));
  }
});
