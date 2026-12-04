// 실험 1-2: 순진한 판과 조심한 판에 잘못된 JSON, async 오류를 보낸다.
// 쓰는 법: node cases/pitfall_crash.ts <naive|careful> <bad-json|async-throw>
// 결과를 JSON 한 줄로 찍는다. 서버가 죽으면 결과를 찍기 전에 이 프로세스가 끝나므로, 실험 스크립트는 종료 코드로 판단한다.
import type { AddressInfo } from "node:net";
import { createPlainServer } from "../src/plain.ts";

const [mode, kind] = process.argv.slice(2);
const server = createPlainServer({ careful: mode === "careful" }).listen(0, "127.0.0.1");
await new Promise((r) => server.once("listening", r));
const base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;

const r =
  kind === "bad-json"
    ? await fetch(`${base}/rentals`, { method: "POST", headers: { "content-type": "application/json" }, body: '{"bookId":1' })
    : await fetch(`${base}/boom`);
// 요청 하나를 처리한 뒤에도 서버가 다음 요청을 받는지 본다.
const after = await fetch(`${base}/books`);
console.log(JSON.stringify({ status: r.status, afterStatus: after.status }));
server.close();
