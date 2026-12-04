import { test } from "node:test";
import assert from "node:assert/strict";

import { createApp } from "../src/app.ts";

const json = { "content-type": "application/json" };

test("올바른 대여는 201, days 기본값 14", async () => {
  const app = createApp();
  const res = await app.inject({ method: "POST", url: "/rentals", headers: json, payload: { bookId: 1, memberId: "M0001" } });
  assert.equal(res.statusCode, 201);
  assert.deepEqual(res.json(), { bookId: 1, memberId: "M0001", days: 14 });
});

test("4단계 Fastify가 받던 글자 \"3\"을 422로 거절한다", async () => {
  const res = await createApp().inject({ method: "POST", url: "/rentals", headers: json, payload: '{"bookId":"3","memberId":"M0001"}' });
  assert.equal(res.statusCode, 422);
  assert.equal(res.headers["content-type"], "application/problem+json; charset=utf-8");
  assert.equal(res.json().errors[0].pointer, "#/bookId");
});

test("판단 순서: 415, 400, 422, 그리고 업무 규칙은 409", async () => {
  const app = createApp();
  const r415 = await app.inject({ method: "POST", url: "/rentals", headers: { "content-type": "text/plain" }, payload: "x" });
  const r400 = await app.inject({ method: "POST", url: "/rentals", headers: json, payload: '{"bookId":' });
  const r422 = await app.inject({ method: "POST", url: "/rentals", headers: json, payload: "[]" });
  const r409 = await app.inject({ method: "POST", url: "/rentals", headers: json, payload: { bookId: 2, memberId: "M0001" } });
  assert.deepEqual([r415.statusCode, r400.statusCode, r422.statusCode, r409.statusCode], [415, 400, 422, 409]);
  assert.equal(r422.json().errors[0].pointer, "#");
  assert.equal(r409.json().type, "https://example.com/problems/out-of-stock");
});

test("주소 /books/01은 404, /books/abc?x=1은 422로 둘 다 알려 준다", async () => {
  const app = createApp();
  assert.equal((await app.inject("/books/01")).statusCode, 404);
  const both = await app.inject("/books/abc?x=1");
  assert.equal(both.statusCode, 422);
  assert.deepEqual(both.json().errors.map((e: { parameter: string }) => e.parameter), ["path.id", "query.x"]);
});

test("목록 쿼리: available=true면 남은 책만, size=0이면 422", async () => {
  const app = createApp();
  const ok = await app.inject("/books?available=true");
  assert.deepEqual(ok.json().map((b: { id: number }) => b.id), [1, 3]);
  assert.equal((await app.inject("/books?size=0")).statusCode, 422);
});

test("Content-Length가 본문과 다르면 500이 아니라 400 RFC 9457", async () => {
  const res = await createApp().inject({ method: "POST", url: "/rentals", headers: { ...json, "content-length": "100" }, payload: '{"bookId":1,"memberId":"M0001"}' });
  assert.equal(res.statusCode, 400);
  assert.equal(res.headers["content-type"], "application/problem+json; charset=utf-8");
});

test("/rentals는 본문 오류와 모르는 쿼리를 한 응답에 함께 알려 준다", async () => {
  const res = await createApp().inject({ method: "POST", url: "/rentals?debug=1", headers: json, payload: { bookId: 0, memberId: "M0001" } });
  assert.equal(res.statusCode, 422);
  assert.deepEqual(res.json().errors.map((e: { pointer?: string; parameter?: string }) => e.pointer ?? e.parameter), ["#/bookId", "query.debug"]);
});

test("없는 책 번호와 틀린 회원 번호를 함께 보내면 404가 아니라 422(값 검사가 먼저)", async () => {
  const res = await createApp().inject({ method: "POST", url: "/rentals", headers: json, payload: { bookId: 99, memberId: "kim" } });
  assert.equal(res.statusCode, 422);
});

test("text/plain 읽기를 지우지 않으면 415 대신 Zod의 422가 나간다", async () => {
  const before = createApp(undefined, { acceptTextPlain: true });
  const res = await before.inject({ method: "POST", url: "/rentals", headers: { "content-type": "text/plain" }, payload: "x" });
  assert.equal(res.statusCode, 422);
  assert.equal(res.json().errors[0].pointer, "#");
});
