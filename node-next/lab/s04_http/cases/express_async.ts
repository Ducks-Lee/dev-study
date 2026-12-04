// 실험 2-2: Express 4와 5에서 async 처리 함수가 던진 오류가 오류 처리 미들웨어까지 가는지 본다.
// 쓰는 법: node cases/express_async.ts <express|express4> <async|sync>
// Express 4에서 async 오류는 잡히지 않아 프로세스가 끝날 수 있다. 그래서 실험 스크립트가 별도 프로세스로 실행하고 종료 코드를 본다.
import type { AddressInfo } from "node:net";
import { createRequire } from "node:module";

const [pkg, kind] = process.argv.slice(2) as ["express" | "express4", "async" | "sync"];
const require = createRequire(import.meta.url);
// eslint-disable-next-line @typescript-eslint/no-explicit-any
const express = require(pkg) as any; // 두 버전을 같은 코드로 쓰려고 타입을 느슨하게 둔다
const version = (require(`${pkg}/package.json`) as { version: string }).version;

const app = express();
app.get("/boom", kind === "async"
  ? async () => {
      await new Promise((r) => setTimeout(r, 1));
      throw new Error("async 오류");
    }
  : () => {
      throw new Error("sync 오류");
    });
// 오류 처리 미들웨어(인자 4개)
// eslint-disable-next-line @typescript-eslint/no-unused-vars
app.use((err: Error, _req: unknown, res: { status(n: number): { json(b: unknown): void } }, _next: unknown) => {
  res.status(500).json({ error: "internal", caughtBy: "오류 처리 미들웨어", message: err.message });
});

const server = app.listen(0, "127.0.0.1");
await new Promise((r) => server.once("listening", r));
const base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
// Express 4 + async에서는 응답이 오지 않고 프로세스가 끝난다. 혹시 끝나지 않으면 2초 뒤 시간 초과로 본다.
const r = await fetch(`${base}/boom`, { signal: AbortSignal.timeout(2000) });
const body = (await r.json()) as { caughtBy?: string };
console.log(JSON.stringify({ version, status: r.status, caughtBy: body.caughtBy ?? null }));
server.close();
