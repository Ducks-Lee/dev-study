// 2단계 실험을 한 번에 돌리고 결과를 results.txt에 남긴다.
// 실행: npm run experiment (이 폴더에서)
// 필요한 것: Node.js 24 이상, npm ci, 비어 있는 127.0.0.1:8140 포트.
// Java 비교까지 하려면 S02_JAVA_HOME에 JDK 21 이상 폴더를 준다(없으면 Java 비교만 건너뜀).
//
// 시간을 재는 실험은 여러 번 돌려 중앙값을 쓴다. 결과가 예상과 다르거나 명령 실행 자체가 실패하면
// results.txt를 쓰지 않고 종료 코드 1로 끝난다. 그때는 이전 results.txt가 최신이 아니므로, 맨 위의 실행 시각을 확인한다.
// 시간 기준은 절대값(예: 40ms 이상)보다 두 방식의 비교(예: A가 B의 5배 이상)로 두어, 컴퓨터가 달라도 원리만 맞으면 통과하게 했다.
import { spawn, spawnSync } from "node:child_process";
import { cpus, release, totalmem } from "node:os";
import { join } from "node:path";
import { writeFileSync } from "node:fs";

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

// 명령을 실행하고 표준 출력의 마지막 줄을 돌려준다. 실패하면 바로 멈춘다.
// env에 undefined를 준 이름은 물려받은 환경 변수에서 지운다.
function run(cmd, args, env = {}) {
  const merged = { ...process.env, ...env };
  for (const [k, v] of Object.entries(env)) if (v === undefined) delete merged[k];
  const r = spawnSync(cmd, args, { cwd: here, encoding: "utf8", env: merged, timeout: 120_000 });
  if (r.error) throw new Error(`${cmd} 실행 실패(2분 시간 제한 포함): ${r.error.message}`);
  if (r.status !== 0) throw new Error(`${cmd} ${args.join(" ")} 실패(종료 코드 ${r.status}):\n${r.stdout}${r.stderr}`);
  return r.stdout.trim().split("\n").at(-1);
}
const runJson = (cmd, args, env) => JSON.parse(run(cmd, args, env));

function stats(values) {
  const s = [...values].sort((a, b) => a - b);
  return { median: s[Math.floor(s.length / 2)], min: s[0], max: s.at(-1), values };
}
const fmt = (st) => `중앙값 ${st.median}ms (가장 짧음 ${st.min}, 가장 긺 ${st.max})`;
// 실험 4의 크기별 결과처럼 서로 비교할 값은 회차별 값도 함께 남긴다.
// 같은 명령을 n번 돌려 항목별 중앙값을 낸다.
function repeat(n, cmd, args, env) {
  const runs = Array.from({ length: n }, () => runJson(cmd, args, env));
  const out = {};
  for (const k of Object.keys(runs[0])) {
    out[k] = typeof runs[0][k] === "number" ? stats(runs.map((r) => r[k])) : runs[0][k];
  }
  return out;
}

// 실험용 서버를 별도 프로세스로 띄우고 "ready"가 나올 때까지 기다린다.
// 서버는 이 스크립트의 환경 변수를 물려받는다. 스레드 묶음 크기가 기본값이 되도록 UV_THREADPOOL_SIZE는 지운다.
function startServer() {
  return new Promise((resolve, reject) => {
    const env = { ...process.env };
    delete env.UV_THREADPOOL_SIZE;
    const child = spawn("node", ["cases/serve.ts", String(PORT)], { cwd: here, env });
    let out = "";
    const fail = (why) => {
      child.kill(); // 준비에 실패했으면 남지 않게 끈다
      reject(new Error(`서버를 띄우지 못함(${why}):\n${out}`));
    };
    child.on("error", (e) => {
      clearTimeout(timer);
      fail(`실행 오류 ${e.message}`);
    });
    const timer = setTimeout(() => fail("5초 안에 준비되지 않음"), 5000);
    child.stdout.on("data", (d) => {
      out += d;
      if (out.includes(`ready ${PORT}`)) {
        clearTimeout(timer);
        resolve(child);
      }
    });
    child.stderr.on("data", (d) => (out += d));
    child.on("exit", (code) => {
      clearTimeout(timer);
      fail(`종료 코드 ${code}. 포트 ${PORT}을 다른 프로그램이 쓰고 있을 수 있다`);
    });
  });
}
// 서버 프로세스를 끄고 완전히 끝날 때까지 기다린다.
function stopServer(child) {
  return new Promise((resolve) => {
    if (child.exitCode !== null || child.signalCode !== null) return resolve(); // 이미 끝났다
    child.removeAllListeners("exit");
    child.on("exit", () => resolve());
    child.kill();
  });
}

const N = 5;
log(`Node.js ${process.version}, ${cpus()[0].model.trim()}, 논리 CPU ${cpus().length}개, 메모리 ${Math.round(totalmem() / 2 ** 30)}GB, OS ${process.platform} ${release()}`);
log(`실행 시각 ${new Date().toISOString()}`);
log(`시간을 재는 실험은 ${N}번씩 돌려 중앙값을 적었다.`);
log();

log("## 실험 1-1. setTimeout(0)으로 예약한 뒤 실행될 때까지 흐른 시간 (cases/timer_lag.ts)");
const lag = repeat(N, "node", ["cases/timer_lag.ts"]);
log(`아무것도 안 할 때: ${fmt(lag.idleMs)}`);
log(`예약 직후 200ms 계산할 때: ${fmt(lag.busyMs)}`);
expect("실험 1-1 계산 중 지연", lag.busyMs.median >= 190, `중앙값 ${lag.busyMs.median}ms가 190ms보다 짧다`);
log();

const server = await startServer();
try {
  const serverInfo = await (await fetch(`${BASE}/stats`)).json();
  log("## 실험 1-2. 로그인 4개와 함께 보낸 책 목록 (cases/block_http.ts, 서버는 별도 프로세스)");
  log(`서버의 UV_THREADPOOL_SIZE: ${serverInfo.threadpoolSize}`);
  const sync = repeat(N, "node", ["cases/block_http.ts", BASE, "sync"]);
  const asyn = repeat(N, "node", ["cases/block_http.ts", BASE, "async"]);
  log(`책 목록만 보낼 때(기준): ${fmt(sync.booksAloneMs)}`);
  log(`해시를 이벤트 루프에서 계산(/login-sync): 책 목록 ${fmt(sync.booksMs)}, 가장 늦은 로그인 ${fmt(sync.slowestLoginMs)}`);
  log(`해시를 스레드 묶음에 맡김(/login-async): 책 목록 ${fmt(asyn.booksMs)}, 가장 늦은 로그인 ${fmt(asyn.slowestLoginMs)}`);
  expect("실험 1-2 책 목록 비교", sync.booksMs.median >= 5 * Math.max(asyn.booksMs.median, 1), `sync ${sync.booksMs.median}ms, async ${asyn.booksMs.median}ms`);
  log();

  log("## 실험 2. 100ms 기다리는 요청 (cases/io_overlap.ts, 서버는 별도 프로세스)");
  const io = repeat(N, "node", ["cases/io_overlap.ts", BASE]);
  log(`10번 차례로: ${fmt(io.sequential10)}`);
  log(`10번 한꺼번에: ${fmt(io.parallel10)}`);
  log(`1,000번 한꺼번에: ${fmt(io.parallel1000)}`);
  log(`1,000번 한꺼번에 보낼 때 서버 안에서 함께 기다린 요청 수의 최댓값: 중앙값 ${io.maxWaiting1000.median}개 (가장 적음 ${io.maxWaiting1000.min}, 가장 많음 ${io.maxWaiting1000.max})`);
  expect("실험 2 차례로", io.sequential10.median >= 1000, `중앙값 ${io.sequential10.median}ms`);
  expect("실험 2 10번 한꺼번에", io.parallel10.median < 300, `중앙값 ${io.parallel10.median}ms`);
  expect("실험 2 1,000번 한꺼번에", io.parallel1000.median < 3000, `중앙값 ${io.parallel1000.median}ms`);
  expect("실험 2 함께 기다림", io.maxWaiting1000.median >= 100, `중앙값 ${io.maxWaiting1000.median}개`);
} finally {
  await stopServer(server);
}
log();

log("## 실험 3. 콜백 실행 순서");
const ioOrder = run("node", ["cases/order_io.ts"]);
log(`파일 읽기 콜백 안에서 예약: ${ioOrder}`);
expect("실험 3-1 순서", ioOrder === "sync → nextTick → promise → setImmediate → setTimeout", ioOrder);
const counts = { setTimeout: 0, setImmediate: 0 };
for (let i = 0; i < 20; i++) counts[run("node", ["cases/order_main.ts"])]++;
log(`메인 모듈에서 예약하고 20번 새로 실행: setTimeout 먼저 ${counts.setTimeout}번, setImmediate 먼저 ${counts.setImmediate}번`);
expect("실험 3-2 횟수", counts.setTimeout + counts.setImmediate === 20, JSON.stringify(counts));
log();

log("## 실험 4. 해시 8개를 스레드 묶음에 한꺼번에 (cases/threadpool.ts)");
// 이 실험은 다른 프로그램의 CPU 사용에 따라 흔들림이 커서 더 많이(9번) 돌린다.
const POOL_N = 9;
log(`이 실험은 ${POOL_N}번씩 돌렸다.`);
const pool = {};
for (const size of ["1", "2", "4", "8"]) {
  pool[size] = repeat(POOL_N, "node", ["cases/threadpool.ts"], { UV_THREADPOOL_SIZE: size });
  log(`UV_THREADPOOL_SIZE=${size}: 8개 모두 ${fmt(pool[size].allMs)}, 해시 1개(이벤트 루프에서) ${fmt(pool[size].oneHashMs)}`);
  log(`  회차별 8개 모두: ${pool[size].allMs.values.join(", ")}`);
}
// 빈 값("")을 주면 기본값이 아니라 다른 값으로 읽힐 수 있어서, 환경 변수 자체를 지우고 실행한다.
const def = repeat(POOL_N, "node", ["cases/threadpool.ts"], { UV_THREADPOOL_SIZE: undefined });
log(`환경 변수 없음(기본값): 8개 모두 ${fmt(def.allMs)}`);
log(`  회차별 8개 모두: ${def.allMs.values.join(", ")}`);
expect("실험 4 크기 1과 8", pool["1"].allMs.median > 1.5 * pool["8"].allMs.median, `1개 ${pool["1"].allMs.median}ms, 8개 ${pool["8"].allMs.median}ms`);
expect("실험 4 기본값은 1개보다 빠름", def.allMs.median < pool["1"].allMs.median * 0.75, `기본값 ${def.allMs.median}ms, 1개 ${pool["1"].allMs.median}ms`);
expect("실험 4 크기 1은 차례로", pool["1"].allMs.median >= 5 * pool["1"].oneHashMs.median, `8개 ${pool["1"].allMs.median}ms, 1개 ${pool["1"].oneHashMs.median}ms`);
log();

const javaHome = process.env.S02_JAVA_HOME;
if (javaHome) {
  log("## 실험 5. Java 스레드 묶음과 가상 스레드 (java/Blocking.java)");
  const javaBin = join(javaHome, "bin", "java");
  const j = repeat(3, javaBin, ["java/Blocking.java"]);
  log(`Java ${j.java}, 3번 실행`);
  log(`계산 요청 4개 뒤 가벼운 요청, 스레드 8개 묶음: ${fmt(j.lightWithPool8Ms)}`);
  log(`계산 요청 4개 뒤 가벼운 요청, 스레드 1개 묶음: ${fmt(j.lightWithPool1Ms)}`);
  log(`100ms 기다리는 요청 200개, 플랫폼 스레드 10개 묶음: ${fmt(j.fixed10x200WaitMs)}`);
  log(`100ms 기다리는 요청 200개, 가상 스레드: ${fmt(j.virtual200WaitMs)}`);
  log(`100ms 기다리는 요청 10,000개, 가상 스레드: ${fmt(j.virtual10000WaitMs)}`);
  expect("실험 5 스레드 8개와 1개", j.lightWithPool1Ms.median >= 10 * Math.max(j.lightWithPool8Ms.median, 1), `8개 ${j.lightWithPool8Ms.median}ms, 1개 ${j.lightWithPool1Ms.median}ms`);
  expect("실험 5 플랫폼 10개", j.fixed10x200WaitMs.median >= 1900, `${j.fixed10x200WaitMs.median}ms`);
  expect("실험 5 같은 200개", j.virtual200WaitMs.median * 5 < j.fixed10x200WaitMs.median, `가상 ${j.virtual200WaitMs.median}ms, 플랫폼 ${j.fixed10x200WaitMs.median}ms`);
  expect("실험 5 가상 스레드", j.virtual10000WaitMs.median < 1000, `${j.virtual10000WaitMs.median}ms`);
} else {
  log("S02_JAVA_HOME 없음: 실험 5(Java 비교)는 건너뜀");
}

if (problems.length > 0) {
  console.error("\n예상과 다른 결과가 있어 results.txt를 쓰지 않았다:");
  for (const p of problems) console.error(`- ${p}`);
  process.exit(1);
}
writeFileSync(join(here, "results.txt"), lines.join("\n") + "\n", "utf8");
