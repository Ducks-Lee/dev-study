// 세 서버(조심한 node:http, Express, Fastify)가 같은 요청에 같은 상태 코드를 돌려주는지 본다.
// 일부러 다르게 동작하는 곳은 "다른 점" 시험으로 따로 적는다.
import { test } from "node:test";
import assert from "node:assert/strict";
import { start, type Kind } from "../cases/servers.ts";

const SAME: [string, string, string | undefined, number][] = [
  ["GET", "/books", undefined, 200],
  ["GET", "/books/1", undefined, 200],
  ["GET", "/books/abc", undefined, 400],
  ["GET", "/books/1.5", undefined, 400],
  ["GET", "/books/99", undefined, 404],
  ["POST", "/rentals", '{"bookId":1}', 201],
  ["POST", "/rentals", '{"bookId":2}', 409],
  ["POST", "/rentals", '{"bookId":99}', 404],
  ["POST", "/rentals", '{"bookId":0}', 400],
  ["POST", "/rentals", '{"bookId":1', 400],
  ["GET", "/boom", undefined, 500],
  ["GET", "/nope", undefined, 404],
];

for (const kind of ["careful", "express", "fastify"] as Kind[]) {
  test(`${kind}: 같은 요청에 같은 상태 코드와 오류 모양`, async () => {
    const run = await start(kind);
    // /boom이 남기는 오류 로그는 시험 출력에서 감춘다
    const origError = console.error;
    console.error = () => {};
    try {
      for (const [method, path, body, status] of SAME) {
        const r = await fetch(run.base + path, { method, body, headers: body ? { "content-type": "application/json" } : {} });
        const json = (await r.json()) as Record<string, unknown>;
        assert.equal(r.status, status, `${method} ${path} ${body ?? ""}`);
        if (status >= 400) assert.equal(typeof json.error, "string", `${method} ${path} 오류 모양`);
      }
    } finally {
      console.error = origError;
      await run.close();
    }
  });
}

test("다른 점: 본문의 글자 \"3\"을 Fastify는 정수로 바꿔 받고(201), 나머지 둘은 거절한다(400)", async () => {
  const got: Record<string, number> = {};
  for (const kind of ["careful", "express", "fastify"] as Kind[]) {
    const run = await start(kind);
    const r = await fetch(`${run.base}/rentals`, { method: "POST", headers: { "content-type": "application/json" }, body: '{"bookId":"3"}' });
    got[kind] = r.status;
    await run.close();
  }
  assert.deepEqual(got, { careful: 400, express: 400, fastify: 201 });
});

test("다른 점: Content-Type이 text/plain이면 조심한 판은 415, Express와 Fastify는 400", async () => {
  const got: Record<string, number> = {};
  for (const kind of ["careful", "express", "fastify"] as Kind[]) {
    const run = await start(kind);
    const r = await fetch(`${run.base}/rentals`, { method: "POST", headers: { "content-type": "text/plain" }, body: '{"bookId":1}' });
    got[kind] = r.status;
    await run.close();
  }
  assert.deepEqual(got, { careful: 415, express: 400, fastify: 400 });
});

test("본문 크기 제한: 2MiB 본문은 세 서버 모두 413", async () => {
  const big = JSON.stringify({ bookId: 1, pad: "x".repeat(2 * 1024 * 1024) });
  for (const kind of ["careful", "express", "fastify"] as Kind[]) {
    const run = await start(kind);
    const r = await fetch(`${run.base}/rentals`, { method: "POST", headers: { "content-type": "application/json" }, body: big });
    assert.equal(r.status, 413, kind);
    await r.arrayBuffer();
    await run.close();
  }
});

test("조심한 판: Content-Length 없이(chunked) 보낸 2MiB 본문도 413", async () => {
  const run = await start("careful");
  const chunk = new Uint8Array(64 * 1024).fill(32);
  let n = 0;
  const body = new ReadableStream({
    pull(c) {
      if (n++ < 32) c.enqueue(chunk);
      else c.close();
    },
  });
  try {
    const r = await fetch(`${run.base}/rentals`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body,
      duplex: "half",
    } as RequestInit);
    assert.equal(r.status, 413);
  } finally {
    await run.close();
  }
});
