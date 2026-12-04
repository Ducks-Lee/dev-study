import { test } from "node:test";
import assert from "node:assert/strict";

import { RentBody } from "../src/schemas.ts";
import { toPointer, validationProblem } from "../src/problem.ts";

test("JSON 포인터는 ~와 /를 바꾸고 URI 조각으로 인코딩한다", () => {
  assert.equal(toPointer(["a/b~c %"]), "#/a~1b~0c%20%25");
  assert.equal(toPointer([]), "#");
  assert.equal(toPointer(["items", 3, "id"]), "#/items/3/id");
});

test("본문 오류 3개를 422 하나에 담고, 보낸 값은 되돌려 주지 않는다", () => {
  const r = RentBody.safeParse({ bookId: "secret-value", memberId: "ab", days: 99 });
  const p = validationProblem([{ where: "body", issues: r.error!.issues }]);
  assert.equal(p.status, 422);
  assert.equal(p.type, "https://example.com/problems/validation-error");
  assert.deepEqual(p.errors?.map((e) => e.pointer), ["#/bookId", "#/memberId", "#/days"]);
  assert.equal(JSON.stringify(p).includes("secret-value"), false);
});

test("모르는 칸은 칸마다 따로 가리킨다", () => {
  const r = RentBody.safeParse({ bookId: 1, memberId: "M0001", stock: 9, role: "admin" });
  const p = validationProblem([{ where: "body", issues: r.error!.issues }]);
  assert.deepEqual(p.errors?.map((e) => [e.code, e.pointer]), [["unrecognized_keys", "#/stock"], ["unrecognized_keys", "#/role"]]);
});

test("짝 없는 서로게이트 키도 위치를 만들고 오류를 던지지 않는다", () => {
  assert.equal(toPointer([String.fromCharCode(0xd800)]), "#/%EF%BF%BD");
});

test("모르는 쿼리 이름이 둘이면 항목도 둘이다", () => {
  const q = { code: "unrecognized_keys", keys: ["x", "y"], path: [], message: "x" } as never;
  assert.deepEqual(validationProblem([{ where: "query", issues: [q] }]).errors?.map((e) => e.parameter), ["query.x", "query.y"]);
});

test("주소 값만 틀리면 404, 쿼리 오류와 섞이면 422로 둘 다 알려 준다", () => {
  const issue = { code: "invalid_format", format: "regex", path: ["id"], message: "x", input: "abc" } as never;
  const q = { code: "unrecognized_keys", keys: ["x"], path: [], message: "x", input: {} } as never;
  assert.equal(validationProblem([{ where: "path", issues: [issue] }]).status, 404);
  const mixed = validationProblem([{ where: "path", issues: [issue] }, { where: "query", issues: [q] }]);
  assert.equal(mixed.status, 422);
  assert.deepEqual(mixed.errors?.map((e) => e.parameter), ["path.id", "query.x"]);
});

test("칸이 없음과 타입이 다름을 다른 문장으로 알려 준다(reportInput)", () => {
  const r = RentBody.safeParse({ bookId: "3" }, { reportInput: true });
  const p = validationProblem([{ where: "body", issues: r.error!.issues }]);
  assert.deepEqual(p.errors?.map((e) => e.detail), ["숫자여야 합니다", "꼭 보내야 하는 값입니다"]);
  assert.equal(JSON.stringify(p).includes('"3"'), false);
});
