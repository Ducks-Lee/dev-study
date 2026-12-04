// 실험 2. parse와 safeParse, 여러 칸 오류를 RFC 9457 응답 하나로, 판단 순서(415 → 400 → 404 → 422, 업무 규칙 409).
import { z } from "zod";

import { createApp } from "../src/app.ts";
import { RentBody } from "../src/schemas.ts";

const out: Record<string, unknown> = {};

// 2-1. parse는 던지고 safeParse는 돌려준다.
try {
  RentBody.parse({ bookId: 0 });
  out.parse = "통과";
} catch (e) {
  out.parse = { threw: e instanceof z.ZodError ? "ZodError" : String(e), issueCount: (e as z.ZodError).issues.length };
}
const s = RentBody.safeParse({ bookId: 0 });
out.safeParse = { success: s.success, issueCount: s.error?.issues.length };

// 2-2. 여러 칸이 틀린 본문 하나.
const app = createApp();
const json = { "content-type": "application/json" };
const multi = await app.inject({ method: "POST", url: "/rentals", headers: json, payload: '{"bookId":"x","memberId":"kim","days":99,"stock":999}' });
const multiBody = multi.json();
multiBody.instance = "urn:uuid:(실행마다 다름)";
out.multi = { status: multi.statusCode, contentType: multi.headers["content-type"], body: multiBody };

// 2-3. 판단 순서. text/plain 읽기를 지우기 전과 뒤.
const plain = { method: "POST" as const, url: "/rentals", headers: { "content-type": "text/plain" }, payload: '{"bookId":1}' };
const before = await createApp(undefined, { acceptTextPlain: true }).inject(plain);
const after = await app.inject(plain);
const cases: Record<string, { status: number; type: string }> = {};
const pick = (r: { statusCode: number; json: () => { type: string } }) => ({ status: r.statusCode, type: r.json().type });
cases["text/plain(읽기를 지우기 전)"] = pick(before);
cases["text/plain(지운 뒤)"] = pick(after);
cases["깨진 JSON"] = pick(await app.inject({ method: "POST", url: "/rentals", headers: json, payload: '{"bookId":' }));
cases["본문이 배열 []"] = pick(await app.inject({ method: "POST", url: "/rentals", headers: json, payload: "[]" }));
cases["남은 권수 0인 책 2번"] = pick(await app.inject({ method: "POST", url: "/rentals", headers: json, payload: { bookId: 2, memberId: "M0001" } }));
cases["없는 책 99번"] = pick(await app.inject({ method: "POST", url: "/rentals", headers: json, payload: { bookId: 99, memberId: "M0001" } }));
cases["GET /books/01"] = pick(await app.inject("/books/01"));
cases["없는 책 99번 + 틀린 회원 번호"] = pick(await app.inject({ method: "POST", url: "/rentals", headers: json, payload: { bookId: 99, memberId: "kim" } }));
cases["bookId 1000000000(범위 밖)"] = pick(await app.inject({ method: "POST", url: "/rentals", headers: json, payload: { bookId: 1_000_000_000, memberId: "M0001" } }));
cases["Content-Length가 본문보다 큼"] = pick(await app.inject({ method: "POST", url: "/rentals", headers: { ...json, "content-length": "100" }, payload: '{"bookId":1,"memberId":"M0001"}' }));
const surrogate = await app.inject({ method: "POST", url: "/rentals", headers: json, payload: '{"bookId":1,"memberId":"M0001","\\ud800":1}' });
cases["짝 없는 서로게이트 키"] = pick(surrogate);
const both = await app.inject("/books/abc?x=1");
cases["GET /books/abc?x=1"] = pick(both);
const twoQueries = await app.inject("/books?x=1&y=2");
cases["GET /books?x=1&y=2"] = pick(twoQueries);
const bodyAndQuery = await app.inject({ method: "POST", url: "/rentals?debug=1", headers: json, payload: { bookId: 0, memberId: "M0001" } });
cases["POST /rentals?debug=1 + bookId 0"] = pick(bodyAndQuery);
out.order = cases;
out.pathAndQuery = both.json().errors;
out.twoQueries = twoQueries.json().errors;
out.bodyAndQuery = bodyAndQuery.json().errors;
out.surrogate = surrogate.json().errors;
console.log(JSON.stringify(out));
