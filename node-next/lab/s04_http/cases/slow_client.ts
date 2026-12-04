// 실험 1-3: 느린 클라이언트. 머리글은 보내고, 본문 100바이트를 0.2초에 1바이트씩 보낸다(다 보내려면 20초).
// 서버가 언제 연결을 끊거나 408을 보내는지 잰다. 6초가 지나도 아무 일 없으면 "6초 동안 그대로"로 본다.
// 쓰는 법: node cases/slow_client.ts <naive|careful|express|fastify> [body|headers|headers-stop]
//   body(기본): 머리글은 한 번에 보내고 본문을 느리게 보낸다.
//   headers: 머리글 앞부분만 보내고, 나머지 머리글을 0.2초에 1바이트씩 보낸다(끝나지 않는 머리글).
//   headers-stop: 머리글 앞부분만 보내고 더 쓰지 않는다. 서버가 보낸 응답(408)을 읽을 수 있는지 본다.
// 서버가 console.error로 남긴 줄도 모아 serverLog에 담는다(서버와 이 클라이언트가 같은 프로세스다).
// 조심한 판은 requestTimeout을 2,000ms로 준다. 나머지는 각자의 기본값 그대로다.
import { connect } from "node:net";
import { start, type Kind } from "./servers.ts";

const kind = process.argv[2] as Kind;
const phase = (["headers", "headers-stop"].includes(process.argv[3] ?? "") ? process.argv[3] : "body") as "body" | "headers" | "headers-stop";
const serverLog: string[] = [];
console.error = (...a: unknown[]) => void serverLog.push(a.map(String).join(" "));
const run = await start(kind, 0, { requestTimeoutMs: 2000 });
const requestTimeout = run.server.requestTimeout;
const headersTimeout = run.server.headersTimeout;
const { port } = new URL(run.base);

const LIMIT_MS = 6000;
let socketError: string | null = null;
const t0 = performance.now();
const outcome = await new Promise<string>((resolve) => {
  const sock = connect(Number(port), "127.0.0.1");
  let got = "";
  sock.on("connect", () => {
    if (phase === "body") {
      sock.write("POST /rentals HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Length: 100\r\n\r\n");
    } else {
      sock.write("GET /books HTTP/1.1\r\nHost: x\r\nX-Slow: ");
    }
    if (phase === "headers-stop") return;
    let n = 0;
    const timer = setInterval(() => {
      if (sock.destroyed || n >= 100) return clearInterval(timer);
      sock.write(phase === "body" ? " " : "a");
      n++;
    }, 200);
    sock.on("close", () => clearInterval(timer));
  });
  sock.on("data", (d) => (got += d));
  sock.on("close", () => {
    const status = /^HTTP\/1\.1 (\d{3})/.exec(got)?.[1];
    resolve(status ? `${status} 응답 뒤 끊김` : "응답 없이 끊김");
  });
  sock.on("error", (e: NodeJS.ErrnoException) => (socketError = e.code ?? e.message));
  setTimeout(() => {
    resolve(`${LIMIT_MS / 1000}초 동안 그대로`);
    sock.destroy();
  }, LIMIT_MS);
});
const ms = Math.round(performance.now() - t0);
await run.close();
console.log(JSON.stringify({ kind, phase, requestTimeout, headersTimeout, outcome, ms, socketError, serverLog }));
