import { test } from "node:test";
import assert from "node:assert/strict";
import { z } from "zod";

import { BookIdParam, ListQuery, RentBody, type RentBodyInput } from "../src/schemas.ts";

// 타입 시험: tsc가 검사한다(npm test는 tsc를 먼저 돌린다). 타입이 다르면 컴파일 오류가 난다.
type Equal<A, B> = (<T>() => T extends A ? 1 : 2) extends (<T>() => T extends B ? 1 : 2) ? true : false;
type Expect<T extends true> = T;
export type _output = Expect<Equal<RentBody, { bookId: number; memberId: string; days: number }>>;
export type _input = Expect<Equal<RentBodyInput, { bookId: number; memberId: string; days?: number | undefined }>>;

test("4단계 Fastify가 받던 글자 bookId \"3\"을 Zod는 거절한다", () => {
  const r = RentBody.safeParse({ bookId: "3", memberId: "M0001" });
  assert.equal(r.success, false);
  assert.deepEqual(r.error?.issues.map((i) => [i.code, i.path.join(".")]), [["invalid_type", "bookId"]]);
});

test("여러 칸의 오류를 한 번에 모은다", () => {
  const r = RentBody.safeParse({ bookId: "x", memberId: "ab", days: 99 });
  assert.deepEqual(r.error?.issues.map((i) => `${i.path.join(".")}:${i.code}`), ["bookId:invalid_type", "memberId:invalid_format", "days:too_big"]);
});

test("days를 빼면 기본값 14가 채워진다", () => {
  assert.deepEqual(RentBody.parse({ bookId: 1, memberId: "M0001" }), { bookId: 1, memberId: "M0001", days: 14 });
});

test("parse는 오류를 던지고 safeParse는 결과로 돌려준다", () => {
  assert.throws(() => RentBody.parse({}), z.ZodError);
  assert.equal(RentBody.safeParse({}).success, false);
});

test("모르는 칸: z.object는 지우고, strictObject는 거절하고, looseObject는 남긴다", () => {
  const input = { bookId: 1, memberId: "M0001", stock: 999 };
  const shape = { bookId: z.int(), memberId: z.string() };
  assert.deepEqual(z.object(shape).parse(input), { bookId: 1, memberId: "M0001" });
  assert.equal(z.strictObject(shape).safeParse(input).error?.issues[0]?.code, "unrecognized_keys");
  assert.deepEqual(z.looseObject(shape).parse(input), input);
  assert.equal(RentBody.safeParse(input).success, false);
});

test("z.coerce.number는 빈 글자·null·true·[5]·1e3·0x10을 숫자로 바꾼다", () => {
  const c = z.coerce.number();
  assert.deepEqual(["", " ", null, true, [5], "1e3", "0x10", " 3 "].map((v) => c.parse(v)), [0, 0, 0, 1, 5, 1000, 16, 3]);
});

test("본문 bookId도 주소와 같은 범위(1–999999999)만 받는다", () => {
  assert.equal(RentBody.safeParse({ bookId: 999_999_999, memberId: "M0001" }).success, true);
  assert.equal(RentBody.safeParse({ bookId: 1_000_000_000, memberId: "M0001" }).error?.issues[0]?.code, "too_big");
});

test("주소 번호는 정규식으로 글자 모양을 먼저 좁혀서 1e3·0x10·공백을 거절한다", () => {
  assert.equal(BookIdParam.parse("12"), 12);
  for (const bad of ["1e3", "0x10", " 3", "0", "01", "", "1.0"]) assert.equal(BookIdParam.safeParse(bad).success, false, bad);
});

test("쿼리: 기본값, 글자 true/false 변환, size 상한 100", () => {
  assert.deepEqual(ListQuery.parse({}), { page: 1, size: 20 });
  assert.deepEqual(ListQuery.parse({ page: "2", available: "false" }), { page: 2, size: 20, available: false });
  assert.equal(ListQuery.safeParse({ size: "101" }).error?.issues[0]?.code, "too_big");
  assert.equal(ListQuery.safeParse({ available: "yes" }).error?.issues[0]?.code, "invalid_value");
});
