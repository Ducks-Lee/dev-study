// 2단계 시험. node:test로 돌린다(Vitest는 7단계에서 다룬다).
// 실행: npm test (tsc로 타입 검사를 먼저 하고 node --test로 실행한다)
// 시간을 재는 시험은 컴퓨터가 바쁠 때도 통과하도록 넉넉한 기준만 둔다. 정확한 수치는 실험 스크립트가 잰다.
import assert from "node:assert/strict";
import type { AddressInfo } from "node:net";
import { after, before, test } from "node:test";

import { orderInIoCycle } from "../src/order.ts";
import { createLibraryServer } from "../src/server.ts";
import { hashAsync, hashSync, spin, waitLikeDb } from "../src/work.ts";

test("입출력 콜백 안에서는 sync → nextTick → promise → setImmediate → setTimeout 순서다", async () => {
  assert.deepEqual(await orderInIoCycle(import.meta.filename), ["sync", "nextTick", "promise", "setImmediate", "setTimeout"]);
});

test("계산하는 동안에는 0ms로 예약한 타이머도 실행되지 않는다", async () => {
  const late = await new Promise<number>((resolve) => {
    const t = performance.now();
    setTimeout(() => resolve(performance.now() - t), 0);
    spin(100);
  });
  assert.ok(late >= 100, `타이머가 ${late}ms 만에 실행됨`);
});

test("기다리는 일 5개는 한꺼번에 기다리면 겹친다", async () => {
  const t0 = performance.now();
  for (let i = 0; i < 5; i++) await waitLikeDb(50);
  const sequential = performance.now() - t0;
  const t1 = performance.now();
  await Promise.all(Array.from({ length: 5 }, () => waitLikeDb(50)));
  const together = performance.now() - t1;
  assert.ok(sequential >= 245, `차례로 ${sequential}ms`);
  assert.ok(together < sequential * 0.6, `한꺼번에 ${together}ms, 차례로 ${sequential}ms`);
});

test("해시를 스레드 묶음에 맡겨도 결과는 같다", async () => {
  assert.equal(await hashAsync("secret"), hashSync("secret"));
});

let base = "";
const server = createLibraryServer();
before(async () => {
  // 시험은 포트 0(운영체제가 빈 포트를 고름)으로 띄워 다른 실험과 겹치지 않게 한다.
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
});
after(() => new Promise<void>((resolve) => server.close(() => resolve())));

test("책 목록과 DB를 기다리는 책 목록은 같은 내용을 돌려준다", async () => {
  const a = await fetch(`${base}/books`);
  const b = await fetch(`${base}/books/from-db`);
  assert.equal(a.status, 200);
  assert.equal(b.status, 200);
  assert.deepEqual(await a.json(), await b.json());
});

test("두 로그인 주소는 같은 해시를 돌려준다", async () => {
  const s = (await (await fetch(`${base}/login-sync?pw=abc`)).json()) as { hash: string };
  const a = (await (await fetch(`${base}/login-async?pw=abc`)).json()) as { hash: string };
  assert.equal(s.hash, a.hash);
  assert.equal(s.hash, hashSync("abc"));
});

test("함께 기다린 요청 수를 센다", async () => {
  await fetch(`${base}/stats?reset=1`);
  await Promise.all(Array.from({ length: 5 }, () => fetch(`${base}/books/from-db`).then((r) => r.arrayBuffer())));
  const stats = (await (await fetch(`${base}/stats`)).json()) as { maxWaiting: number };
  assert.equal(stats.maxWaiting, 5);
});

test("없는 주소는 404", async () => {
  const res = await fetch(`${base}/nothing`);
  assert.equal(res.status, 404);
  assert.deepEqual(await res.json(), { error: "not-found" });
});
