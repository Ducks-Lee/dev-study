// 실험 2-1: Express 미들웨어는 등록한 순서대로 돈다. 순서를 잘못 두면 어떻게 되는지 본다.
// 결과를 JSON 한 줄로 찍는다.
import express, { type ErrorRequestHandler } from "express";
import type { AddressInfo } from "node:net";

async function serve(app: express.Express, path: string, init?: RequestInit) {
  const server = app.listen(0, "127.0.0.1");
  await new Promise((r) => server.once("listening", r));
  const r = await fetch(`http://127.0.0.1:${(server.address() as AddressInfo).port}${path}`, init);
  const text = await r.text();
  server.close();
  return {
    status: r.status,
    contentType: (r.headers.get("content-type") ?? "").split(";")[0],
    // Express 기본 오류 처리기가 HTML에 코드 위치(파일 경로와 줄)를 실었는지
    showsStack: text.includes("express_order.ts"),
    body: r.headers.get("content-type")?.startsWith("application/json") ? text : "(HTML 생략)",
  };
}
const onError: ErrorRequestHandler = (_err, _req, res, _next) => void res.status(500).json({ error: "internal" });

// ① 기록 미들웨어를 경로 앞에 둔 경우와 뒤에 둔 경우
let logBefore = 0;
const a = express();
a.use((_req, _res, next) => (logBefore++, next()));
a.get("/books", (_req, res) => void res.json([]));
await serve(a, "/books");

let logAfter = 0;
const b = express();
b.get("/books", (_req, res) => void res.json([]));
b.use((_req, _res, next) => (logAfter++, next())); // 경로가 이미 응답을 끝내서 여기까지 오지 않는다
await serve(b, "/books");

// ② 오류 처리 미들웨어를 경로 뒤에 둔 경우와 앞에 둔 경우
const c = express();
c.get("/boom", () => {
  throw new Error("x");
});
c.use(onError);
const errorAfter = await serve(c, "/boom");

const d = express();
d.use(onError); // 경로보다 앞: 이 뒤에서 난 오류는 이 미들웨어를 지나지 않는다
d.get("/boom", () => {
  throw new Error("x");
});
const errorBefore = await serve(d, "/boom");

// 같은 잘못을 운영 모드(NODE_ENV=production과 같은 설정)에서 하면 기본 처리기가 무엇을 보여 주는가
const d2 = express();
d2.set("env", "production");
d2.use(onError);
d2.get("/boom", () => {
  throw new Error("x");
});
const errorBeforeProd = await serve(d2, "/boom");

// ③ 본문 읽기(express.json)를 경로 뒤에 둔 경우: 경로에서는 req.body가 아직 없다
const e = express();
e.post("/rentals", (req, res) => void res.json({ bodyType: typeof req.body }));
e.use(express.json());
const jsonAfter = await serve(e, "/rentals", { method: "POST", headers: { "content-type": "application/json" }, body: '{"bookId":1}' });

console.log(JSON.stringify({ logBefore, logAfter, errorAfter, errorBefore, errorBeforeProd, jsonAfter }));
