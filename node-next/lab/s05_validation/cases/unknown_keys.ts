// 실험 3-1. 모르는 칸: strip(기본), strict, loose. 그리고 loose로 받은 값을 저장된 책에 펼쳐 넣으면 생기는 일.
import { z } from "zod";

const shape = { title: z.string().min(1) };
const input = { title: "HTTP 완벽 가이드 2판", stock: 999 };
const saved = { id: 3, title: "HTTP 완벽 가이드", stock: 1 };

const results: Record<string, unknown> = {};
for (const [name, schema] of [
  ["z.object(기본)", z.object(shape)],
  ["z.strictObject", z.strictObject(shape)],
  ["z.looseObject", z.looseObject(shape)],
] as const) {
  const r = schema.safeParse(input);
  // 책 제목 고치기 처리 함수가 검증 결과를 저장된 책에 그대로 펼쳐 넣는다고 하자.
  results[name] = r.success
    ? { parsed: r.data, afterUpdate: { ...saved, ...r.data } }
    : { rejected: r.error.issues.map((i) => ({ code: i.code, keys: "keys" in i ? i.keys : undefined })) };
}
console.log(JSON.stringify(results));
