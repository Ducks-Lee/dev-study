import assert from "node:assert/strict";
import { test } from "node:test";
import { canRent } from "../src/domain.ts";

test("남은 권수가 1 이상이면 대여할 수 있다", () => {
  assert.equal(canRent({ stock: 1 }), "ok");
});
test("남은 권수가 0이면 out_of_stock", () => {
  assert.equal(canRent({ stock: 0 }), "out_of_stock");
});
test("책이 없으면 not_found", () => {
  assert.equal(canRent(undefined), "not_found");
});
