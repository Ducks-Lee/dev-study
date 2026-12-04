// 실험 3-2. 글자를 숫자로 바꾸는 방법 네 가지에 같은 입력을 넣는다. 그리고 Fastify가 쿼리를 읽은 모양.
import Fastify from "fastify";
import { z } from "zod";

import { createApp } from "../src/app.ts";

const schemas = {
  "z.number()": z.number(),
  "z.coerce.number()": z.coerce.number(),
  "z.coerce.number().int().min(1)": z.coerce.number().int().min(1),
  "정규식 + transform": z.string().regex(/^[1-9][0-9]{0,8}$/).transform(Number),
} as const;
const inputs: unknown[] = ["3", " 3 ", "", " ", "1e3", "0x10", "3.0", "12abc", "Infinity", null, true, [5], 3];

const table = inputs.map((v) => {
  const row: Record<string, string> = { input: JSON.stringify(v) };
  for (const [name, s] of Object.entries(schemas)) {
    const r = s.safeParse(v);
    row[name] = r.success ? `통과 → ${JSON.stringify(r.data)}` : `거절(${r.error.issues[0]?.code})`;
  }
  return row;
});

// Fastify가 쿼리를 어떤 모양으로 넘기는지: 같은 이름이 두 번 오면?
const echo = Fastify();
echo.get("/q", async (req) => req.query);
const shapes: Record<string, unknown> = {};
for (const q of ["page=2", "page=2&page=3", "page=", "available=true"]) shapes[q] = (await echo.inject(`/q?${q}`)).json();

const app = createApp();
const listStatus: Record<string, number> = {};
for (const q of ["page=2", "page=2&page=3", "page=", "page=1e3", "size=101"]) listStatus[q] = (await app.inject(`/books?${q}`)).statusCode;

console.log(JSON.stringify({ table, shapes, listStatus }));
