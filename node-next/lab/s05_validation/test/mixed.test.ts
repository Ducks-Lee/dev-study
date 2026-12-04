import { test } from "node:test";
import assert from "node:assert/strict";

import { Library } from "../src/library.ts";
import { TrustingLibrary, importRentals, mixedRentBody } from "../src/mixed.ts";

test("나쁜 예: 남은 1권을 동시에 두 번 검사하면 둘 다 통과해 -1권이 된다", async () => {
  const lib = new TrustingLibrary([{ id: 3, title: "HTTP 완벽 가이드", stock: 1 }]);
  const schema = mixedRentBody(lib, 5);
  const one = async () => {
    const r = await schema.safeParseAsync({ bookId: 3, memberId: "M0001" });
    if (r.success) await lib.rent(r.data, 5);
    return r.success;
  };
  assert.deepEqual(await Promise.all([one(), one()]), [true, true]);
  assert.equal(lib.books[0]?.stock, -1);
});

test("나쁜 예: 스키마를 지나지 않는 두 번째 입구는 규칙을 건너뛴다", async () => {
  const lib = new TrustingLibrary([{ id: 2, title: "데이터 중심 애플리케이션 설계", stock: 0 }]);
  await importRentals(lib, [{ bookId: 2, memberId: "M0001", days: 14 }]);
  assert.equal(lib.books[0]?.stock, -1);
});

test("나쁜 예: 비동기 refine이 든 스키마를 safeParse(동기)로 부르면, refine까지 가는 값에서 오류를 던진다", () => {
  const schema = mixedRentBody(new TrustingLibrary([]), 0);
  assert.throws(() => schema.safeParse({ bookId: 1, memberId: "M0001" }));
  // 앞의 타입 오류로 refine이 건너뛰어지면 던지지 않고 실패 결과를 돌려준다.
  assert.equal(schema.safeParse({ bookId: "x", memberId: "M0001" }).success, false);
});

test("바른 예: 도메인이 확인과 변경을 한 번에 하므로 두 번째 대여는 out_of_stock", () => {
  const lib = new Library([{ id: 3, title: "HTTP 완벽 가이드", stock: 1 }]);
  const cmd = { bookId: 3, memberId: "M0001", days: 14 };
  assert.deepEqual([lib.rent(cmd).kind, lib.rent(cmd).kind], ["rented", "out_of_stock"]);
  assert.equal(lib.find(3)?.stock, 0);
});
