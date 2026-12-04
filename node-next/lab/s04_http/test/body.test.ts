// 본문 읽기 도우미 시험. 가짜 스트림으로 조각 경계와 끊김을 만든다.
import { test } from "node:test";
import assert from "node:assert/strict";
import { PassThrough } from "node:stream";
import { isJsonContentType, readBodyLimited, readBodyNaive } from "../src/plain.ts";

// "가"의 UTF-8 3바이트를 두 조각으로 나눠 보낸다.
function splitHangul() {
  const bytes = Buffer.from('{"note":"가"}', "utf8");
  const cut = bytes.indexOf(Buffer.from("가", "utf8")) + 1; // 첫 바이트 뒤에서 자른다
  return [bytes.subarray(0, cut), bytes.subarray(cut)];
}

test("순진한 본문 읽기는 조각 경계에 걸친 한글을 깨뜨리고, 조심한 본문 읽기는 깨뜨리지 않는다", async () => {
  const [a, b] = splitHangul();
  const s1 = new PassThrough();
  const naive = readBodyNaive(s1);
  s1.write(a);
  s1.end(b);
  assert.notEqual(JSON.parse(await naive).note, "가");

  const s2 = new PassThrough();
  const careful = readBodyLimited(s2, 1024);
  s2.write(a);
  s2.end(b);
  assert.equal(JSON.parse((await careful).toString("utf8")).note, "가");
});

test("Content-Length가 없으면(chunked) 받은 바이트를 세다가 제한을 넘는 순간 거절한다", async () => {
  const s = new PassThrough();
  const p = readBodyLimited(s, 10);
  s.write(Buffer.alloc(6));
  s.write(Buffer.alloc(6)); // 12바이트 > 10
  await assert.rejects(p, { name: "Error" });
});

test("본문을 다 받기 전에 연결이 끊기면 조심한 본문 읽기는 실패로 끝난다", async () => {
  const s = new PassThrough();
  const p = readBodyLimited(s, 1024);
  s.write("{");
  s.destroy();
  await assert.rejects(p);
});

test("Content-Type은 미디어 유형만 대소문자 없이 비교한다", () => {
  assert.equal(isJsonContentType("application/json"), true);
  assert.equal(isJsonContentType("Application/JSON; charset=utf-8"), true);
  assert.equal(isJsonContentType("application/jsonx"), false);
  assert.equal(isJsonContentType(undefined), false);
});
