// 실험 1. 1단계(타입은 실행 때 사라짐)와 4단계(Fastify가 글자 "3"을 받음)의 같은 입력을 Zod에 넣는다.
import Fastify from "fastify";
import { z } from "zod";

import type { Book } from "../src/library.ts";
import { createApp } from "../src/app.ts";

const raw = '{"id":1,"title":"객체지향의 사실과 오해","stock":"2"}';

// (가) 1단계 방식: 타입만 붙인다.
const typed = JSON.parse(raw) as Book;
const typedResult = typed.stock + 1;

// (나) Zod 스키마로 검사한다.
const BookSchema = z.object({ id: z.int().min(1), title: z.string().min(1), stock: z.int().min(0) });
type FromSchema = z.infer<typeof BookSchema>; // { id: number; title: string; stock: number }
const checked = BookSchema.safeParse(JSON.parse(raw));

// (다) 강제 변환을 켠 스키마.
const Coercing = BookSchema.extend({ stock: z.coerce.number().int().min(0) });
const coerced = Coercing.parse(JSON.parse(raw)) satisfies FromSchema;

// (라) 4단계와 같은 본문 스키마(기본 설정)를 붙인 확인용 경로와, 이 단계 서버에 같은 본문을 보낸다.
// 확인용 경로는 대여를 하지 않고, 처리 함수가 받은 본문을 그대로 돌려준다(4단계 서버의 실제 대여 응답은 201).
const f4 = Fastify();
f4.post("/rentals", { schema: { body: { type: "object", properties: { bookId: { type: "integer", minimum: 1 } }, required: ["bookId"] } } }, async (req) => req.body);
const body = '{"bookId":"3","memberId":"M0001"}';
const r4 = await f4.inject({ method: "POST", url: "/rentals", headers: { "content-type": "application/json" }, payload: body });
const r5 = await createApp().inject({ method: "POST", url: "/rentals", headers: { "content-type": "application/json" }, payload: body });

console.log(JSON.stringify({
  typed: { value: typedResult, type: typeof typedResult },
  zod: checked.success ? { success: true } : { success: false, issues: checked.error.issues.map((i) => ({ path: i.path.join("."), code: i.code, message: i.message })) },
  coerced: { stock: coerced.stock, type: typeof coerced.stock },
  fastify4: { status: r4.statusCode, body: r4.json() },
  zodServer: { status: r5.statusCode, errors: r5.json().errors },
}));
