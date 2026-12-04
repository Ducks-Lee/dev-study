// 6단계 실험을 한 번에 돌리고 결과를 results.txt에 남긴다.
// 실행: npm run experiment (이 폴더에서). 필요한 것: Node.js 24 이상, npm ci, Docker, 인터넷(실험 5가 npm 저장소에서 패키지를 받는다).
// 시작할 때 node-next/lab/compose.yml로 PostgreSQL(nn-lab, 127.0.0.1:5590)을 띄우고, 끝나면 컨테이너를 내린다(볼륨은 남긴다).
// 이미 떠 있었으면 내리지 않는다. 실습용 DB에서만 실행한다: 환경 변수 NN_PG_BASE를 바꾸면 그 주소의 library_test를 지우고 다시 만든다.
// 결과가 예상과 다르거나 명령 실행 자체가 실패하면 results.txt를 쓰지 않고 종료 코드 1로 끝난다.
// 그때 폴더에 남은 results.txt는 이전 실행의 결과다. 맨 위의 실행 시각으로 구분한다.
// 판정은 주로 문장 수, 대여 건수, 남은 권수, 오류 종류로 한다. 시간은 두 곳만 판정한다:
// 3-1(묶음 1개가 20개보다 5배 넘게 오래 걸리는가), 3-3(연결 기다림 상한이나 트랜잭션 시간 제한만큼 걸렸는가). 나머지 시간과 건수는 기록만 한다.
import { spawnSync } from "node:child_process";
import { cpus, release, totalmem } from "node:os";
import { join } from "node:path";
import { readFileSync, writeFileSync } from "node:fs";

const here = import.meta.dirname;
const labDir = join(here, "..");
const lines = [];
const problems = [];
const log = (s = "") => {
  console.log(s);
  lines.push(s);
};
function expect(label, ok, detail) {
  if (!ok) problems.push(`${label}: ${detail}`);
}
function sh(cmd, args, cwd) {
  const r = spawnSync(cmd, args, { cwd, encoding: "utf8", timeout: 300_000 });
  if (r.error) throw new Error(`${cmd} ${args.join(" ")} 실행 실패: ${r.error.message}`);
  if (r.status !== 0) throw new Error(`${cmd} ${args.join(" ")} 실패(종료 코드 ${r.status}): ${(r.stderr || r.stdout).split("\n").slice(-5).join(" / ")}`);
  return r.stdout;
}
function runJson(file, extraEnv = {}) {
  const r = spawnSync("node", [file], { cwd: here, encoding: "utf8", timeout: 900_000, env: { ...process.env, ...extraEnv } });
  if (r.error) throw new Error(`node ${file} 실행 실패(시간 제한 포함): ${r.error.message}`);
  if (r.status !== 0) throw new Error(`node ${file} 실패(종료 코드 ${r.status}): ${r.stderr.split("\n").slice(0, 6).join(" / ")}`);
  return JSON.parse(r.stdout.trim().split("\n").at(-1));
}
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

const lock = JSON.parse(readFileSync(join(here, "package-lock.json"), "utf8")).packages;
const ver = (p) => lock[`node_modules/${p}`]?.version;

let started = false;
const t0 = Date.now();
try {
  const wasRunning = sh("docker", ["compose", "ps", "-q", "--status", "running"], labDir).trim() !== "";
  sh("docker", ["compose", "up", "-d", "--wait"], labDir);
  started = !wasRunning;
  const pgVersion = sh("docker", ["compose", "exec", "-T", "postgres", "psql", "-U", "nn", "-d", "library", "-tAc", "SHOW server_version"], labDir).trim();
  sh("node", [join(here, "node_modules", "prisma", "build", "index.js"), "generate"], here);

  log(`Node.js ${process.version}, ${cpus()[0].model.trim()}, 논리 CPU ${cpus().length}개, 메모리 ${Math.round(totalmem() / 2 ** 30)}GB, OS ${process.platform} ${release()}`);
  log(`PostgreSQL ${pgVersion}(Docker, 같은 컴퓨터), pg ${ver("pg")}, drizzle-orm ${ver("drizzle-orm")}, drizzle-kit ${ver("drizzle-kit")}, prisma ${ver("prisma")}, @prisma/client ${ver("@prisma/client")}, @prisma/adapter-pg ${ver("@prisma/adapter-pg")}`);
  // npm은 Windows에서 .cmd라 셸로 실행한다. 명령은 이 파일에 적은 고정 문자열뿐이다.
  const npmOut = (cmd) => spawnSync(`npm ${cmd}`, { cwd: here, encoding: "utf8", shell: true, timeout: 120_000 }).stdout.trim();
  log(`npm ${npmOut("--version")}(실험 5. 이 컴퓨터의 npm 설정과 캐시를 그대로 쓴다), npm 저장소의 prisma latest 꼬리표: ${npmOut("view prisma dist-tags.latest")}`);
  log(`실행 시각 ${new Date().toISOString()}`);

  // ---- 실험 1 ----
  log("\n## 실험 1. 세 방식이 DB에 보낸 SQL (cases/sql_compare.ts)");
  const e1 = runJson("cases/sql_compare.ts");
  for (const name of ["pg", "drizzle", "prisma"]) {
    const r = e1[name];
    log(`\n### ${name}`);
    log(`책 목록: ${r.listBooks.sql.join(" ; ")}`);
    for (const k of ["rentConditional", "rentForUpdate", "rentNoLock", "rentNotFound"]) log(`${k}: ${r[k].count}문장`), r[k].sql.forEach((s) => log(`    ${s}`));
    log(`대여 목록 하나씩(대여 103건): ${r.oneByOne.count}문장. 처음 두 문장: ${r.oneByOne.first3.slice(0, 2).join(" ; ")}`);
    log(`대여 목록 한 번에: ${r.joined.count}문장`);
    r.joined.sql.forEach((s) => log(`    ${s.length > 300 ? s.slice(0, 300) + ` …(전체 ${s.length}자, 자리표시자 ${(s.match(/\$\d+/g) || []).length}개)` : s}`));
    if (r.relational) log(`Drizzle 관계 질의(findMany with): ${r.relational.count}문장`), r.relational.sql.forEach((s) => log(`    ${s}`));
    if (r.findUniqueAll) log(`Prisma findUnique를 Promise.all로: ${r.findUniqueAll.count}문장. 둘째 문장 자리표시자 ${(r.findUniqueAll.sql[1].match(/\$\d+/g) || []).length}개`);
    log(`대여 1,000건 읽기 시간(5번 중앙값): 하나씩 ${r.time1000.oneByOneMs}ms, 한 번에 ${r.time1000.joinedMs}ms (회차별 ${r.time1000.oneRuns.join(", ")} / ${r.time1000.joinRuns.join(", ")})`);
    expect(`1 ${name} 하나씩`, r.oneByOne.count === 104 && r.oneByOne.rows === 103, JSON.stringify(r.oneByOne.count));
    expect(`1 ${name} 한 번에`, r.joined.count === (name === "prisma" ? 2 : 1) && r.joined.rows === 103, JSON.stringify(r.joined.count));
    expect(`1 ${name} 조건부 대여`, r.rentConditional.count === 4 && /stock" > \$\d|stock > 0/.test(r.rentConditional.sql[1]), JSON.stringify(r.rentConditional.sql));
    expect(`1 ${name} FOR UPDATE`, r.rentForUpdate.count === 5 && /for update/i.test(r.rentForUpdate.sql[1]), JSON.stringify(r.rentForUpdate.sql));
    expect(`1 ${name} 트랜잭션 경계`, /^begin$/i.test(r.rentNoLock.sql[0]) && /^commit$/i.test(r.rentNoLock.sql.at(-1)), JSON.stringify(r.rentNoLock.sql));
  }
  expect("1 drizzle 관계 질의", e1.drizzle.relational.count === 1 && /left join lateral/.test(e1.drizzle.relational.sql[0]), JSON.stringify(e1.drizzle.relational));
  expect("1 prisma include는 IN", / IN \(/.test(e1.prisma.joined.sql[1]), e1.prisma.joined.sql[1].slice(0, 80));
  expect("1 prisma Promise.all 묶음", e1.prisma.findUniqueAll.count === 2 && / IN \(/.test(e1.prisma.findUniqueAll.sql[1]), JSON.stringify(e1.prisma.findUniqueAll.count));

  // ---- 실험 2 ----
  log("\n## 실험 2. 남은 1권에 동시 요청 2개를 20번 (cases/race.ts)");
  log("열 이름: 방식, 묶는 법/조건, 남은 권수보다 많이 빌린 회차, 빌린 건수 합, out_of_stock 합, 오류, 회차 끝 남은 권수 분포, 회차 끝 대여 건수 분포");
  const e2 = runJson("cases/race.ts");
  for (const [name, byMode] of Object.entries(e2)) {
    for (const [m, t] of Object.entries(byMode)) {
      log(`${name} | ${m} | ${t.twoRented}/${t.rounds} | ${t.rented} | ${t.outOfStock} | ${t.errors.length} | ${JSON.stringify(t.finalStock)} | ${JSON.stringify(t.rentalsPerRound)}`);
      expect(`2 ${name} ${m} 오류`, t.errors.length === 0, t.errors[0]);
    }
    expect(`2 ${name} nolock`, byMode["nolock/pause5"].twoRented === 20 && same(byMode["nolock/pause5"].finalStock, { 0: 20 }), JSON.stringify(byMode["nolock/pause5"]));
    for (const m of ["for_update/pause5", "conditional/pause5"]) expect(`2 ${name} ${m}`, byMode[m].twoRented === 0 && byMode[m].rented === 20 && byMode[m].outOfStock === 20 && same(byMode[m].finalStock, { 0: 20 }), JSON.stringify(byMode[m]));
    for (const m of ["for_update/10req-stock3", "conditional/10req-stock3"]) expect(`2 ${name} ${m}`, byMode[m].rented === 60 && same(byMode[m].rentalsPerRound, { 3: 20 }) && same(byMode[m].finalStock, { 0: 20 }), JSON.stringify(byMode[m]));
    expect(`2 ${name} nolock 10개`, byMode["nolock/10req-stock3"].twoRented === 20, JSON.stringify(byMode["nolock/10req-stock3"]));
  }

  // ---- 실험 3 ----
  log("\n## 실험 3. 연결 묶음 (cases/pool.ts)");
  const e3 = runJson("cases/pool.ts");
  log("3-1. 동시 요청 20개, 요청마다 연결 하나로 50ms(pg_sleep). 3번 중앙값");
  log("묶음 크기 | 전체 시간 | 연결을 기다린 시간 중앙값 | 가장 오래 기다림 | 가장 많이 줄 선 수 | 회차별 전체 시간");
  for (const [max, b] of Object.entries(e3.burst)) log(`${max} | ${b.totalMs}ms | ${b.waitMedianMs}ms | ${b.waitMaxMs}ms | ${b.peakWaiting} | ${b.totalRuns.join(", ")}`);
  log(`3-2. 연결 2개, 요청 20개(각 200ms), connectionTimeoutMillis 300: 성공 ${e3.timeout.ok}, 실패 ${e3.timeout.failed}, 메시지 "${e3.timeout.message}", 전체 ${e3.timeout.totalMs}ms`);
  log("3-3. 실수: 트랜잭션 안에서 대여 기록을 트랜잭션 밖(묶음, db, prisma)으로 넣고 오류를 낸다. 처음 상태: 남은 권수 1, 대여 0건");
  for (const [k, v] of Object.entries(e3.mistakes)) {
    log(`${k}: ${v.ms}ms, 오류 "${v.error}", 끝난 뒤 남은 권수 ${v.after.stock}, 대여 ${v.after.rentals}건, 쓴 연결 ${v.connectionsUsed}개`);
    v.sql.forEach((s) => log(`    ${s}`));
  }
  const b = e3.burst;
  expect("3-1 크기 1은 줄을 선다", b[1].peakWaiting >= 15 && b[1].totalMs > 5 * b[20].totalMs, JSON.stringify(b[1]));
  expect("3-1 크기 20은 줄이 없다", b[20].peakWaiting === 0, JSON.stringify(b[20]));
  expect("3-2", e3.timeout.failed > 0 && e3.timeout.message === "timeout exceeded when trying to connect", JSON.stringify(e3.timeout));
  const M = e3.mistakes;
  for (const k of ["pg/max10", "drizzle/max10", "prisma/max10"]) expect(`3-3 ${k}`, M[k].after.stock === 1 && M[k].after.rentals === 1 && M[k].connectionsUsed === 2, JSON.stringify(M[k]));
  for (const k of ["pg/max1", "drizzle/max1", "prisma/max1"])
    expect(`3-3 ${k}`, same(M[k].after, { stock: 1, rentals: 0 }) && /timeout exceeded when trying to connect/.test(M[k].error) && M[k].ms >= 1900 && M[k].sql.length === 3 && /^#1 rollback/i.test(M[k].sql[2]), JSON.stringify(M[k]));
  const N = M["prisma/max1-noPoolTimeout"];
  expect("3-3 prisma/max1-noPoolTimeout", same(N.after, { stock: 1, rentals: 1 }) && N.ms >= 2900 && N.connectionsUsed === 1 && /ROLLBACK/.test(N.sql[2]) && /INSERT/.test(N.sql[3]), JSON.stringify(N));

  // ---- 실험 4 ----
  log("\n## 실험 4. 마이그레이션 파일 (cases/migrations.mjs)");
  const e4 = runJson("cases/migrations.mjs");
  const P = e4.prisma;
  const D = e4.drizzle;
  log(`Prisma 파일: ${P.files.join(", ")}`);
  log(`Prisma 기록 표: ${P.tables.filter((t) => !t.endsWith(".books") && !t.endsWith(".rentals")).join(", ")}`);
  log("Prisma 처음 마이그레이션:");
  P.initSql.split("\n").forEach((l) => log(`    ${l}`));
  log("Prisma 둘째(author NOT NULL 추가, 책 1권 있는 표):");
  P.addSql.split("\n").forEach((l) => log(`    ${l}`));
  log(`  migrate dev --create-only 경고: ${P.addWarning.join(" / ")}`);
  log(`  migrate deploy: 종료 코드 ${P.deployStatus}, ${P.deployError.join(" / ")}`);
  log(`  적용 기록: ${P.applied.join(" ; ")}`);
  log(`  실패 뒤 books 열: ${P.columns.filter((c) => c.startsWith("books.")).join(", ")}`);
  log(`drizzle-kit generate(둘째) 출력 끝 줄: ${D.addOutput.join(" / ")}`);
  log(`drizzle-kit 파일: ${D.files.join(", ")}`);
  log(`drizzle-kit 기록 표: ${D.tables.filter((t) => !t.endsWith(".books") && !t.endsWith(".rentals")).join(", ")}`);
  log("drizzle-kit 처음 마이그레이션:");
  D.initSql.split("\n").forEach((l) => log(`    ${l}`));
  log("drizzle-kit 둘째:");
  D.addSql.split("\n").forEach((l) => log(`    ${l}`));
  log(`  drizzle-kit migrate: 종료 코드 ${D.migrateStatus}, 오류 문장 줄 ${D.migrateError.length}개, 마지막 출력 "${D.migrateTail.at(-1).replace(/\x1b\[[0-9;]*[A-Za-z]/g, "")}"(화면 제어 문자는 지움)`);
  log(`  같은 파일을 drizzle-orm의 migrate 함수로 적용: ${D.codeMigrateError}`);
  log(`  적용 기록 ${D.applied}건, books 열: ${D.columns.filter((c) => c.startsWith("books.")).join(", ")}`);
  expect("4 prisma", P.initStatus === 0 && P.addStatus === 0 && P.deployStatus === 1 && P.deployError.some((l) => l.includes("P3018")) && P.applied.length === 2 && /끝남=false/.test(P.applied[1]) && !P.columns.some((c) => c.startsWith("books.author")), JSON.stringify(P));
  expect("4 prisma 경고", P.addWarning.length > 0 && /Warnings/.test(P.addSql), JSON.stringify(P.addWarning));
  expect("4 prisma 파일", same(P.files, ["<시각>_init/migration.sql", "<시각>_add_author/migration.sql", "migration_lock.toml"]), JSON.stringify(P.files));
  expect("4 drizzle 파일", same(D.files, ["0000_init.sql", "0001_add_author.sql", "meta/0000_snapshot.json", "meta/0001_snapshot.json", "meta/_journal.json"]), JSON.stringify(D.files));
  expect("4 drizzle", D.initStatus === 0 && D.initMigrateStatus === 0 && D.addStatus === 0 && D.migrateStatus === 1 && D.applied === 1 && !D.columns.some((c) => c.startsWith("books.author")), JSON.stringify(D));
  expect("4 drizzle 코드 적용 오류", /contains null values/.test(D.codeMigrateError ?? ""), D.codeMigrateError);

  // ---- 실험 5 ----
  log("\n## 실험 5. 저장소 패키지(prisma@7.10.1)의 설치 스크립트와 allowScripts (cases/install_scripts.mjs)");
  const e5 = runJson("cases/install_scripts.mjs");
  for (const r of e5) {
    log(`${r.label}: 종료 코드 ${r.status}, 실행된 스크립트 [${r.ran.join(", ")}], 경고 ${r.warned ? "있음" : "없음"}, 오류 ${r.errorLine ?? "없음"}, 설치 직후 schema-engine 파일 ${r.engineFileAfterInstall ? "있음" : "없음"}`);
    if (r.firstCli) log(`    처음 CLI 실행(migrate diff): 종료 코드 ${r.firstCli.status}, SQL 출력 ${r.firstCli.printedCreateTable ? "됨" : "안 됨"}, 그 뒤 schema-engine 파일 ${r.firstCli.engineFileAfterCli ? "있음" : "없음"}`);
  }
  expect("5 기본값", e5[0].status === 0 && e5[0].ran.length === 2 && e5[0].warned && e5[0].engineFileAfterInstall, JSON.stringify(e5[0]));
  expect("5 이름 false", e5[1].status === 0 && e5[1].ran.length === 0 && !e5[1].warned && !e5[1].engineFileAfterInstall && e5[1].firstCli.printedCreateTable && e5[1].firstCli.engineFileAfterCli, JSON.stringify(e5[1]));
  expect("5 이름 true + strict", e5[2].status === 0 && e5[2].ran.length === 2 && !e5[2].warned, JSON.stringify(e5[2]));
  expect("5 하나만 true + strict", e5[3].status === 1 && /ESTRICTALLOWSCRIPTS/.test(e5[3].errorLine ?? "") && e5[3].ran.length === 0, JSON.stringify(e5[3]));
  log(`
전체 실행 시간 ${Math.round((Date.now() - t0) / 1000)}초`);
} finally {
  if (started) {
    const d = spawnSync("docker", ["compose", "down"], { cwd: labDir, encoding: "utf8", timeout: 120_000 });
    if (d.status !== 0) problems.push(`docker compose down 실패(종료 코드 ${d.status}): ${d.stderr}`);
  }
}

if (problems.length) {
  console.error(`\n예상과 다른 결과 ${problems.length}개. results.txt를 쓰지 않는다:`);
  problems.forEach((p) => console.error(`- ${p}`));
  process.exit(1);
}
writeFileSync(join(here, "results.txt"), lines.join("\n") + "\n");
console.log("\nresults.txt에 기록함");
