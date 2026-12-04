// 실험 3-1: 세 서버가 일부러 다르게 동작하는 요청을 모아 상태 코드와 오류 메시지를 찍는다.
import { start, type Kind } from "./servers.ts";

const cases: { name: string; method: string; path: string; body?: string; type?: string }[] = [
  { name: "본문 bookId가 글자 \"3\"", method: "POST", path: "/rentals", body: '{"bookId":"3"}' },
  { name: "Content-Type text/plain", method: "POST", path: "/rentals", body: '{"bookId":1}', type: "text/plain" },
  { name: "주소의 책 번호 abc", method: "GET", path: "/books/abc" },
  { name: "본문 없이 POST", method: "POST", path: "/rentals", body: "", type: "application/json" },
  { name: "GET /rentals(메서드가 틀림)", method: "GET", path: "/rentals" },
  { name: "주소의 책 번호 01", method: "GET", path: "/books/01" },
];
const out: Record<string, Record<string, string>> = {};
for (const kind of ["careful", "express", "fastify"] as Kind[]) {
  const run = await start(kind);
  for (const c of cases) {
    const r = await fetch(run.base + c.path, {
      method: c.method,
      body: c.body,
      headers: c.body !== undefined ? { "content-type": c.type ?? "application/json" } : {},
    });
    const j = (await r.json()) as { error?: string; message?: string; id?: number };
    const allow = r.headers.get("allow");
    (out[c.name] ??= {})[kind] =
      `${r.status} ${j.error ?? (j.id !== undefined ? `id ${j.id}` : "")}` +
      `${j.message && r.status === 400 ? ` (${j.message})` : ""}${allow ? ` Allow: ${allow}` : ""}`;
  }
  await run.close();
}
console.log(JSON.stringify(out));
