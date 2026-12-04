// 실험 1-1: 큰 본문(기본 50MiB)을 보낼 때 서버가 얼마나 읽고, 메모리를 얼마나 쓰는지 본다.
// 쓰는 법: node --expose-gc cases/big_body.ts <naive|careful|express|fastify> [MiB]
// 서버와 보내는 쪽이 같은 프로세스에 있다. 보내는 쪽은 64KiB 조각 하나를 되풀이해 보내므로 본문 전체를 메모리에 들지 않는다.
import { request } from "node:http";
import { start, type Kind } from "./servers.ts";

const kind = process.argv[2] as Kind;
const mib = Number(process.argv[3] ?? "50");
const total = mib * 1024 * 1024;
const run = await start(kind);
const { port } = new URL(run.base);

// 올바른 JSON이 되도록 {"bookId":1,"pad":"xxxx...."} 모양으로 만든다.
const head = Buffer.from('{"bookId":1,"pad":"');
const tail = Buffer.from('"}');
const piece = Buffer.alloc(64 * 1024, "x".charCodeAt(0));

(globalThis as { gc?: () => void }).gc?.();
const before = process.memoryUsage();
let peakRss = before.rss;
let peakHeap = before.heapUsed;
let peakBuffers = before.arrayBuffers;
const sampler = setInterval(() => {
  const m = process.memoryUsage();
  peakRss = Math.max(peakRss, m.rss);
  peakHeap = Math.max(peakHeap, m.heapUsed);
  peakBuffers = Math.max(peakBuffers, m.arrayBuffers);
}, 2);

const t0 = performance.now();
let sent = 0;
const result = await new Promise<{ status: number | string }>((resolve) => {
  const req = request(
    { host: "127.0.0.1", port, path: "/rentals", method: "POST", headers: { "content-type": "application/json", "content-length": String(total) } },
    (res) => {
      res.resume();
      res.on("end", () => resolve({ status: res.statusCode ?? 0 }));
    },
  );
  req.on("error", (e: NodeJS.ErrnoException) => resolve({ status: `연결 오류 ${e.code ?? e.message}` }));
  let aborted = false;
  req.on("close", () => (aborted = true));
  const write = () => {
    if (sent === 0) {
      req.write(head);
      sent += head.length;
    }
    while (!aborted && sent < total - tail.length) {
      const n = Math.min(piece.length, total - tail.length - sent);
      sent += n;
      if (!req.write(n === piece.length ? piece : piece.subarray(0, n))) return void req.once("drain", write);
    }
    if (!aborted) req.end(tail), (sent += tail.length);
  };
  write();
});
const ms = performance.now() - t0;
clearInterval(sampler);
await run.close();
const MiB = (n: number) => Math.round((n / 1024 / 1024) * 10) / 10;
console.log(
  JSON.stringify({
    kind,
    status: result.status,
    ms: Math.round(ms),
    sentMiB: MiB(sent),
    rssGrowMiB: MiB(peakRss - before.rss),
    heapGrowMiB: MiB(peakHeap - before.heapUsed),
    buffersGrowMiB: MiB(peakBuffers - before.arrayBuffers),
  }),
);
