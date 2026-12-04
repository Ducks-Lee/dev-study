// 4단계 실험을 한 번에 돌리고 결과를 results.txt에 남긴다.
// 실행: npm run experiment (이 폴더에서)
// 필요한 것: Node.js 24 이상, npm ci, 비어 있는 127.0.0.1:8140 포트(처리량 실험에서 쓴다).
//
// 결과가 예상과 다르거나 명령 실행 자체가 실패하면 results.txt를 쓰지 않고 종료 코드 1로 끝난다.
// 그때는 이전 results.txt가 최신이 아니므로 맨 위의 실행 시각을 확인한다.
// 시간 기준은 절대값보다 두 방식의 비교로 두어, 컴퓨터가 달라도 원리만 맞으면 통과하게 했다.
import { spawn, spawnSync } from "node:child_process";
import { cpus, release, totalmem } from "node:os";
import { join } from "node:path";
import { readFileSync, writeFileSync } from "node:fs";
import { createServer as createNetServer } from "node:net";

const here = import.meta.dirname;
const PORT = 8140;
const BASE = `http://127.0.0.1:${PORT}`;
const lines = [];
const problems = [];
const log = (s = "") => {
  console.log(s);
  lines.push(s);
};
function expect(label, ok, detail) {
  if (!ok) problems.push(`${label}: ${detail}`);
}

// 명령을 실행한다. 종료 코드와 표준 출력 마지막 줄, 표준 오류 첫 줄을 돌려준다(실패해도 멈추지 않는다).
function runRaw(args, extraArgs = []) {
  const r = spawnSync("node", [...extraArgs, ...args], { cwd: here, encoding: "utf8", timeout: 120_000 });
  if (r.error) throw new Error(`node ${args.join(" ")} 실행 실패(2분 시간 제한 포함): ${r.error.message}`);
  const firstErr = r.stderr.split("\n").find((l) => /^\w*Error/.test(l.trim())) ?? r.stderr.split("\n")[0] ?? "";
  return { code: r.status, signal: r.signal, stdout: r.stdout.trim(), last: r.stdout.trim().split("\n").at(-1) ?? "", firstErr: firstErr.trim() };
}
// 성공해야 하는 명령: 마지막 줄을 JSON으로 읽는다. 실패하면 멈춘다.
function runJson(args, extraArgs = []) {
  const r = runRaw(args, extraArgs);
  if (r.code !== 0) throw new Error(`node ${args.join(" ")} 실패(종료 코드 ${r.code}): ${r.firstErr}`);
  return JSON.parse(r.last);
}
const median = (xs) => [...xs].sort((a, b) => a - b)[Math.floor(xs.length / 2)];

// 처리량 실험용 서버를 별도 프로세스로 띄운다.
function startServer(kind) {
  return new Promise((resolve, reject) => {
    const child = spawn("node", ["cases/serve.ts", kind, String(PORT)], { cwd: here });
    let out = "";
    const fail = (why) => {
      child.kill();
      reject(new Error(`${kind} 서버를 띄우지 못함(${why}):\n${out}`));
    };
    const timer = setTimeout(() => fail("10초 안에 준비되지 않음"), 10_000);
    child.on("error", (e) => (clearTimeout(timer), fail(`실행 오류 ${e.message}`)));
    child.stdout.on("data", (d) => {
      out += d;
      if (out.includes(`ready ${PORT}`)) (clearTimeout(timer), resolve(child));
    });
    child.stderr.on("data", (d) => (out += d));
    child.on("exit", (code) => (clearTimeout(timer), fail(`종료 코드 ${code}. 포트 ${PORT}을 다른 프로그램이 쓰고 있을 수 있다`)));
  });
}
function stopServer(child) {
  return new Promise((resolve) => {
    if (child.exitCode !== null || child.signalCode !== null) return resolve();
    child.removeAllListeners("exit");
    child.on("exit", () => resolve());
    child.kill();
  });
}

// 실험 4가 쓰는 포트가 비어 있는지 맨 처음에 확인한다(앞 실험을 다 돌린 뒤에야 실패하지 않도록).
await new Promise((resolve, reject) => {
  const probe = createNetServer();
  probe.once("error", (e) => reject(new Error(`포트 ${PORT}을 쓸 수 없다(${e.code}). 그 포트를 쓰는 프로그램을 끄고 다시 실행한다`)));
  probe.listen(PORT, "127.0.0.1", () => probe.close(resolve));
});

const pkg = JSON.parse(readFileSync(join(here, "package-lock.json"), "utf8")).packages;
const ver = (p) => pkg[`node_modules/${p}`]?.version;
log(`Node.js ${process.version}, ${cpus()[0].model.trim()}, 논리 CPU ${cpus().length}개, 메모리 ${Math.round(totalmem() / 2 ** 30)}GB, OS ${process.platform} ${release()}`);
log(`express ${ver("express")}, express4(비교용) ${ver("express4")}, fastify ${ver("fastify")}, autocannon ${ver("autocannon")}`);
log(`실행 시각 ${new Date().toISOString()}`);
log();

// ---------------------------------------------------------------------------
log("## 실험 1-1. 50MiB 본문을 POST /rentals로 보낸다 (cases/big_body.ts, 3번 중앙값)");
log("서버와 보내는 쪽이 같은 프로세스다. 메모리 증가는 실험 전보다 늘어난 양을 2ms마다 읽어 가장 컸던 값이다(서버만 쓴 양이 아니고, 2ms 사이의 순간 최대는 놓칠 수 있다).");
log("'보낸 양'은 보내는 쪽이 소켓에 넘긴 양이다(서버가 받은 양이 아니다). 응답 칸은 받은 상태 코드, 또는 응답을 받지 못했을 때의 연결 오류다.");
const big = {};
for (const kind of ["naive", "careful", "express", "fastify"]) {
  const runs = [0, 1, 2].map(() => runJson(["cases/big_body.ts", kind, "50"], ["--expose-gc"]));
  const m = (k) => median(runs.map((r) => r[k]));
  big[kind] = { status: runs.map((r) => r.status), ms: m("ms"), sentMiB: m("sentMiB"), rssGrowMiB: m("rssGrowMiB"), heapGrowMiB: m("heapGrowMiB") };
  log(`${kind}: 응답 ${[...new Set(big[kind].status)].join(" / ")}, 걸린 시간 ${big[kind].ms}ms, 보낸 양 ${big[kind].sentMiB}MiB, RSS 증가 ${big[kind].rssGrowMiB}MiB, 힙 증가 ${big[kind].heapGrowMiB}MiB`);
}
expect("실험 1-1 순진한 판은 다 받음", big.naive.status.every((s) => s === 201) && big.naive.heapGrowMiB >= 50, JSON.stringify(big.naive));
// 조심한 판과 Fastify는 "413을 받았거나, 413을 읽기 전에 연결이 끊김" 둘 중 하나여야 한다. 어느 쪽인지는 관찰값으로 남긴다.
const earlyReject = (st) => st === 413 || /^연결 오류 (ECONNRESET|EPIPE)/.test(String(st));
expect("실험 1-1 조심한 판은 일찍 멈춤", big.careful.status.every(earlyReject) && big.careful.sentMiB < 10 && big.careful.rssGrowMiB * 5 < big.naive.rssGrowMiB, JSON.stringify(big.careful));
expect("실험 1-1 Fastify는 일찍 멈춤", big.fastify.status.every(earlyReject) && big.fastify.sentMiB < 10 && big.fastify.rssGrowMiB * 5 < big.naive.rssGrowMiB, JSON.stringify(big.fastify));
expect("실험 1-1 Express는 끝까지 받고 413", big.express.status.every((s) => s === 413) && big.express.sentMiB >= 50 && big.express.heapGrowMiB * 5 < big.naive.heapGrowMiB, JSON.stringify(big.express));
log("2MiB 본문도 한 번씩 보낸다:");
for (const kind of ["careful", "express", "fastify"]) {
  const r = runJson(["cases/big_body.ts", kind, "2"], ["--expose-gc"]);
  log(`${kind}: 응답 ${r.status}`);
  expect(`실험 1-1 2MiB ${kind}`, r.status === 413, JSON.stringify(r));
}
log();

// ---------------------------------------------------------------------------
log("## 실험 1-2. 잘못된 JSON과 async 오류 (cases/pitfall_crash.ts, 별도 프로세스)");
for (const mode of ["naive", "careful"]) {
  for (const kind of ["bad-json", "async-throw"]) {
    const r = runRaw(["cases/pitfall_crash.ts", mode, kind]);
    // 순진한 판이 "예상한 오류로" 끝났는지 본다: 종료 코드 1, 신호로 끝나지 않음, 결과 줄을 못 찍음, 표준 오류에 예상한 오류
    const expectedErr = kind === "bad-json" ? /^SyntaxError/ : /처리 중 예상 못 한 오류/;
    if (r.code === 0) {
      const j = JSON.parse(r.last);
      log(`${mode} ${kind}: 응답 ${j.status}, 그다음 요청 ${j.afterStatus}, 프로세스 종료 코드 0`);
      expect(`실험 1-2 ${mode} ${kind}`, mode === "careful" && j.afterStatus === 200 && j.status === (kind === "bad-json" ? 400 : 500), JSON.stringify(j));
    } else {
      log(`${mode} ${kind}: 응답 전에 프로세스가 끝남(종료 코드 ${r.code}). 오류: ${r.firstErr}`);
      expect(`실험 1-2 ${mode} ${kind}`, mode === "naive" && r.code === 1 && r.signal === null && r.stdout === "" && expectedErr.test(r.firstErr), JSON.stringify(r));
    }
  }
}
log();

// ---------------------------------------------------------------------------
log("## 실험 1-3. 느린 클라이언트 (cases/slow_client.ts). 0.2초에 1바이트씩 보내고 6초까지 본다");
log("조심한 판만 requestTimeout과 headersTimeout을 둘 다 2,000ms로, 확인 간격을 200ms로 줬다(평소 설정은 30초). 나머지는 각자의 기본값이고 6초까지만 지켜봤다.");
log("headers-stop은 머리글 앞부분만 보내고 더 쓰지 않는 경우다(서버가 보낸 응답을 읽을 수 있는지 보려고 조심한 판에만 한다).");
const slow = {};
const phaseName = { body: "본문을 느리게", headers: "머리글을 느리게", "headers-stop": "머리글을 보내다 멈춤" };
for (const kind of ["naive", "careful", "express", "fastify"]) {
  for (const phase of kind === "careful" ? ["body", "headers", "headers-stop"] : ["body", "headers"]) {
    const r = runJson(["cases/slow_client.ts", kind, phase]);
    slow[`${kind}-${phase}`] = r;
    const extra = [r.socketError ? `보내는 쪽 소켓 오류 ${r.socketError}` : "", r.serverLog.length ? `서버 로그: ${r.serverLog.join(" / ")}` : ""].filter(Boolean).join(", ");
    log(`${kind} ${phaseName[phase]}: requestTimeout ${r.requestTimeout}ms, headersTimeout ${r.headersTimeout}ms → ${r.outcome} (${r.ms}ms)${extra ? `. ${extra}` : ""}`);
  }
}
for (const phase of ["body", "headers", "headers-stop"]) {
  const c = slow[`careful-${phase}`];
  expect(`실험 1-3 조심한 판 ${phase}`, c.outcome.includes("끊김") && c.ms >= 1800 && c.ms < 4000, JSON.stringify(c));
}
expect("실험 1-3 조심한 판 멈춤은 408", slow["careful-headers-stop"].outcome.startsWith("408"), JSON.stringify(slow["careful-headers-stop"]));
expect("실험 1-3 조심한 판 본문은 처리 중 끊김", slow["careful-body"].serverLog.some((l) => l.includes("연결이 끊겨")), JSON.stringify(slow["careful-body"]));
for (const k of ["naive", "express", "fastify"]) {
  for (const phase of ["body", "headers"]) expect(`실험 1-3 ${k} ${phase}`, slow[`${k}-${phase}`].outcome.includes("그대로") && slow[`${k}-${phase}`].socketError === null, JSON.stringify(slow[`${k}-${phase}`]));
}
expect("실험 1-3 기본값", slow["naive-body"].requestTimeout === 300000 && slow["express-body"].requestTimeout === 300000 && slow["fastify-body"].requestTimeout === 0, "requestTimeout 기본값이 예상과 다름");
log();

// ---------------------------------------------------------------------------
log("## 실험 2-1. Express 미들웨어 순서 (cases/express_order.ts)");
const order = runJson(["cases/express_order.ts"]);
log(`기록 미들웨어를 경로 앞에 둠: ${order.logBefore}번 실행 / 경로 뒤에 둠: ${order.logAfter}번 실행`);
log(`오류 처리 미들웨어를 경로 뒤에 둠: ${order.errorAfter.status} ${order.errorAfter.contentType} ${order.errorAfter.body}`);
log(`오류 처리 미들웨어를 경로 앞에 둠(개발 모드): ${order.errorBefore.status} ${order.errorBefore.contentType}, 코드 위치가 응답에 보임: ${order.errorBefore.showsStack}`);
log(`같은 잘못, 운영 모드(env=production): ${order.errorBeforeProd.status} ${order.errorBeforeProd.contentType}, 코드 위치가 응답에 보임: ${order.errorBeforeProd.showsStack}`);
log(`express.json()을 경로 뒤에 둠: ${order.jsonAfter.status} ${order.jsonAfter.body}`);
expect(
  "실험 2-1",
  order.logBefore === 1 &&
    order.logAfter === 0 &&
    order.errorAfter.status === 500 && order.errorAfter.contentType === "application/json" &&
    order.errorBefore.status === 500 && order.errorBefore.contentType === "text/html" && order.errorBefore.showsStack &&
    order.errorBeforeProd.status === 500 && !order.errorBeforeProd.showsStack &&
    order.jsonAfter.status === 200 && order.jsonAfter.body.includes('"bodyType":"undefined"'),
  JSON.stringify(order),
);
log();

log("## 실험 2-2. async 처리 함수가 던진 오류 (cases/express_async.ts, 별도 프로세스)");
for (const p of ["express", "express4"]) {
  for (const k of ["sync", "async"]) {
    const r = runRaw(["cases/express_async.ts", p, k]);
    if (r.code === 0) {
      const j = JSON.parse(r.last);
      log(`${p}(${j.version}) ${k} 오류: ${j.status}, 잡은 곳: ${j.caughtBy}`);
      expect(`실험 2-2 ${p} ${k}`, j.status === 500 && j.caughtBy === "오류 처리 미들웨어" && !(p === "express4" && k === "async"), JSON.stringify(j));
    } else {
      log(`${p}(${ver(p)}) ${k} 오류: 응답 전에 프로세스가 끝남(종료 코드 ${r.code}). 오류: ${r.firstErr}`);
      // 요청 시간 초과(TimeoutError)로 끝난 것과 구분하려고, 표준 오류의 첫 오류가 처리 함수가 던진 그 오류인지 본다
      expect(`실험 2-2 ${p} ${k}`, p === "express4" && k === "async" && r.code === 1 && r.signal === null && r.stdout === "" && /^Error: async 오류/.test(r.firstErr), JSON.stringify(r));
    }
  }
}
log();

// ---------------------------------------------------------------------------
log("## 실험 3-1. 세 서버가 다르게 답하는 요청 (cases/compare.ts)");
const cmp = runJson(["cases/compare.ts"]);
for (const [name, byKind] of Object.entries(cmp)) log(`${name}: 조심한 판 ${byKind.careful} | Express ${byKind.express} | Fastify ${byKind.fastify}`);
const want = {
  '본문 bookId가 글자 "3"': ["400", "400", "201"],
  "Content-Type text/plain": ["415", "400", "400"],
  "주소의 책 번호 abc": ["400", "400", "400"],
  "본문 없이 POST": ["400", "400", "400"],
  "GET /rentals(메서드가 틀림)": ["405", "404", "404"],
  "주소의 책 번호 01": ["400", "400", "200"],
};
for (const [name, [c, e, f]] of Object.entries(want)) {
  const got = cmp[name];
  expect(`실험 3-1 ${name}`, got && got.careful.startsWith(c) && got.express.startsWith(e) && got.fastify.startsWith(f), JSON.stringify(got));
}
log();

log("## 실험 3-2, 3-3. Fastify 플러그인 캡슐화와 로그 (cases/fastify_plugin.ts)");
const plug = runJson(["cases/fastify_plugin.ts"]);
const show = (o) => `플러그인 안 경로: 꾸밈 보임 ${o.insideSeesRule}, 훅 ${o.insideHook ?? "안 돔"} / 플러그인 밖 경로: 꾸밈 보임 ${o.outsideSeesRule}, 훅 ${o.outsideHook ?? "안 돔"}`;
log(`그냥 register: ${show(plug.encapsulated)}`);
log(`fastify-plugin으로 감싸 register: ${show(plug.withFastifyPlugin)}`);
log(`logger를 켜면 요청 하나에 로그 ${plug.logLinesPerRequest}줄: ${plug.logMessages.join(", ")}. 칸: ${plug.logKeys.join(", ")}`);
const e = plug.encapsulated;
const w = plug.withFastifyPlugin;
expect("실험 3-2", e.insideSeesRule && e.insideHook === "ran" && e.outsideSeesRule === false && e.outsideHook === null && w.insideSeesRule && w.insideHook === "ran" && w.outsideSeesRule === true && w.outsideHook === "ran", JSON.stringify(plug));
expect("실험 3-3", plug.logLinesPerRequest === 2 && plug.hasResponseTime && plug.logKeys.includes("reqId"), JSON.stringify(plug));
log();

// ---------------------------------------------------------------------------
const ROUNDS = 3;
const SECS = 5;
log(`## 실험 4. 처리량 (cases/bench.ts, autocannon 연결 50개, ${SECS}초, ${ROUNDS}회)`);
log("서버는 별도 프로세스, autocannon도 별도 프로세스다. 같은 컴퓨터에서 CPU를 나눠 쓴다.");
log("회차마다 서버를 띄우는 순서를 한 칸씩 돌린다(1회차 조심한 판→Express→Fastify, 2회차 Express→Fastify→조심한 판, ...). 주소마다 1초씩 데운 뒤 잰다.");
log("응답 시간은 회차마다 autocannon이 낸 중앙값과 99번째 백분위 값을, 세 회차에 걸쳐 다시 중앙값으로 고른 것이다.");
const kinds = ["careful", "express", "fastify"];
const bench = Object.fromEntries(kinds.map((k) => [k, { books: [], db: [] }]));
for (let round = 0; round < ROUNDS; round++) {
  const order4 = kinds.map((_, i) => kinds[(i + round) % kinds.length]);
  for (const kind of order4) {
    const child = await startServer(kind);
    try {
      runJson(["cases/bench.ts", BASE, "/books", "1"]); // 데우기 1초
      bench[kind].books.push(runJson(["cases/bench.ts", BASE, "/books", String(SECS)]));
      runJson(["cases/bench.ts", BASE, "/books-db", "1"]); // 데우기 1초
      bench[kind].db.push(runJson(["cases/bench.ts", BASE, "/books-db", String(SECS)]));
    } finally {
      await stopServer(child);
    }
  }
}
const sum = (rows) => ({ rps: median(rows.map((r) => r.rps)), p50: median(rows.map((r) => r.p50)), p99: median(rows.map((r) => r.p99)), errors: rows.reduce((a, r) => a + r.errors, 0), all: rows.map((r) => r.rps) });
const S = Object.fromEntries(kinds.map((k) => [k, { books: sum(bench[k].books), db: sum(bench[k].db) }]));
for (const k of kinds) {
  log(`${k} /books(바로 답함): 초당 ${S[k].books.rps}건(회차별 ${S[k].books.all.join(", ")}), 응답 시간 중앙값 ${S[k].books.p50}ms, 99번째 ${S[k].books.p99}ms, 오류 ${S[k].books.errors}`);
  log(`${k} /books-db(20ms 기다림): 초당 ${S[k].db.rps}건(회차별 ${S[k].db.all.join(", ")}), 응답 시간 중앙값 ${S[k].db.p50}ms, 99번째 ${S[k].db.p99}ms, 오류 ${S[k].db.errors}`);
}
const dbRps = kinds.map((k) => S[k].db.rps);
const booksRps = kinds.map((k) => S[k].books.rps);
log(`/books 가장 많음과 가장 적음의 비: ${(Math.max(...booksRps) / Math.min(...booksRps)).toFixed(2)}배, /books-db: ${(Math.max(...dbRps) / Math.min(...dbRps)).toFixed(2)}배`);
// 아래 두 기준은 이 실습의 판정선이다. 어느 서버가 더 빠른지는 판정하지 않고 관찰값으로만 남긴다.
expect("실험 4 오류 없음", kinds.every((k) => S[k].books.errors === 0 && S[k].db.errors === 0), JSON.stringify(S));
expect("실험 4 기다리는 주소는 비슷", Math.max(...dbRps) / Math.min(...dbRps) < 1.2, `초당 ${dbRps.join(", ")}`);
expect("실험 4 바로 답하는 주소가 훨씬 많이 처리", Math.min(...booksRps) > 3 * Math.max(...dbRps), `books ${booksRps.join(", ")}, db ${dbRps.join(", ")}`);

if (problems.length > 0) {
  console.error("\n예상과 다른 결과가 있어 results.txt를 쓰지 않았다:");
  for (const p of problems) console.error(`- ${p}`);
  process.exit(1);
}
writeFileSync(join(here, "results.txt"), lines.join("\n") + "\n", "utf8");
console.log("\nresults.txt에 기록함");
