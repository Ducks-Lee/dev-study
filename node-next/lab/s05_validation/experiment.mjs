// 5단계 실험을 한 번에 돌리고 결과를 results.txt에 남긴다.
// 실행: npm run experiment (이 폴더에서). 필요한 것: Node.js 24 이상, npm ci. 포트는 쓰지 않는다(Fastify inject로 요청을 넣는다).
//
// 결과가 예상과 다르거나 명령 실행 자체가 실패하면 results.txt를 쓰지 않고 종료 코드 1로 끝난다.
// 그때 폴더에 남은 results.txt는 이전 실행의 결과다. 맨 위의 실행 시각으로 구분한다.
// 실험 5(검증 비용)의 시간은 판정하지 않고 기록만 한다. 판정은 "검증 방식들이 같은 답을 냈는가"만 본다.
import { spawnSync } from "node:child_process";
import { cpus, release, totalmem } from "node:os";
import { join } from "node:path";
import { readFileSync, writeFileSync } from "node:fs";

const here = import.meta.dirname;
const lines = [];
const problems = [];
const log = (s = "") => {
  console.log(s);
  lines.push(s);
};
function expect(label, ok, detail) {
  if (!ok) problems.push(`${label}: ${detail}`);
}
function runJson(args) {
  const r = spawnSync("node", args, { cwd: here, encoding: "utf8", timeout: 120_000 });
  if (r.error) throw new Error(`node ${args.join(" ")} 실행 실패(2분 시간 제한 포함): ${r.error.message}`);
  if (r.status !== 0) throw new Error(`node ${args.join(" ")} 실패(종료 코드 ${r.status}): ${r.stderr.split("\n").slice(0, 5).join(" / ")}`);
  return JSON.parse(r.stdout.trim().split("\n").at(-1));
}
const median = (xs) => [...xs].sort((a, b) => a - b)[Math.floor(xs.length / 2)];
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

const pkg = JSON.parse(readFileSync(join(here, "package-lock.json"), "utf8")).packages;
const ver = (p) => pkg[`node_modules/${p}`]?.version;
log(`Node.js ${process.version}, ${cpus()[0].model.trim()}, 논리 CPU ${cpus().length}개, 메모리 ${Math.round(totalmem() / 2 ** 30)}GB, OS ${process.platform} ${release()}`);
log(`zod ${ver("zod")}, ajv ${ver("ajv")}, fastify ${ver("fastify")}`);
log(`실행 시각 ${new Date().toISOString()}`);

// 실험 1
log("\n## 실험 1. 1단계와 4단계의 같은 입력을 Zod에 넣는다 (cases/erased.ts)");
const e1 = runJson(["cases/erased.ts"]);
log(`(가) 타입만 붙임: stock + 1 = ${JSON.stringify(e1.typed.value)} (${e1.typed.type})`);
log(`(나) Zod 스키마: ${e1.zod.success ? "통과" : "거절 " + JSON.stringify(e1.zod.issues)}`);
log(`(다) z.coerce.number(): stock = ${e1.coerced.stock} (${e1.coerced.type})`);
log(`(라) 4단계와 같은 본문 스키마(기본 설정)를 붙인 확인용 경로에 {"bookId":"3",...}: ${e1.fastify4.status}, 처리 함수가 받은 본문 ${JSON.stringify(e1.fastify4.body)}`);
log(`    이 단계 서버(Zod)에 같은 본문: ${e1.zodServer.status}, errors ${JSON.stringify(e1.zodServer.errors)}`);
expect("1-가", e1.typed.value === "21" && e1.typed.type === "string", JSON.stringify(e1.typed));
expect("1-나", !e1.zod.success && e1.zod.issues.length === 1 && e1.zod.issues[0].path === "stock" && e1.zod.issues[0].code === "invalid_type", JSON.stringify(e1.zod));
expect("1-다", e1.coerced.stock === 2 && e1.coerced.type === "number", JSON.stringify(e1.coerced));
expect("1-라 Fastify", e1.fastify4.status === 200 && e1.fastify4.body.bookId === 3, JSON.stringify(e1.fastify4));
expect("1-라 Zod", e1.zodServer.status === 422 && e1.zodServer.errors[0]?.pointer === "#/bookId", JSON.stringify(e1.zodServer));

// 실험 2
log("\n## 실험 2. parse와 safeParse, 여러 칸 오류를 RFC 9457 응답 하나로, 판단 순서 (cases/problems.ts)");
const e2 = runJson(["cases/problems.ts"]);
log(`2-1. parse({bookId:0}): ${JSON.stringify(e2.parse)} / safeParse: ${JSON.stringify(e2.safeParse)}`);
log(`2-2. 본문 {"bookId":"x","memberId":"kim","days":99,"stock":999} → ${e2.multi.status}, ${e2.multi.contentType}`);
log(JSON.stringify(e2.multi.body, null, 2));
log("2-3. 판단 순서");
for (const [k, v] of Object.entries(e2.order)) log(`${k}: ${v.status} ${v.type}`);
log(`GET /books/abc?x=1의 errors: ${JSON.stringify(e2.pathAndQuery)}`);
log(`GET /books?x=1&y=2의 errors: ${JSON.stringify(e2.twoQueries)}`);
log(`POST /rentals?debug=1 + bookId 0의 errors: ${JSON.stringify(e2.bodyAndQuery)}`);
log(`짝 없는 서로게이트 키의 errors: ${JSON.stringify(e2.surrogate)}`);
expect("2-1", e2.parse.threw === "ZodError" && e2.parse.issueCount === 2 && e2.safeParse.success === false && e2.safeParse.issueCount === 2, JSON.stringify([e2.parse, e2.safeParse]));
expect("2-2", e2.multi.status === 422 && e2.multi.contentType.startsWith("application/problem+json") && same(e2.multi.body.errors.map((e) => e.pointer), ["#/bookId", "#/memberId", "#/days", "#/stock"]), JSON.stringify(e2.multi));
const P = "https://example.com/problems/";
const wantOrder = {
  "text/plain(읽기를 지우기 전)": [422, P + "validation-error"], "text/plain(지운 뒤)": [415, P + "unsupported-media-type"],
  "깨진 JSON": [400, P + "malformed-json"], "본문이 배열 []": [422, P + "validation-error"],
  "남은 권수 0인 책 2번": [409, P + "out-of-stock"], "없는 책 99번": [404, "about:blank"], "GET /books/01": [404, "about:blank"],
  "없는 책 99번 + 틀린 회원 번호": [422, P + "validation-error"], "bookId 1000000000(범위 밖)": [422, P + "validation-error"],
  "Content-Length가 본문보다 큼": [400, "about:blank"], "짝 없는 서로게이트 키": [422, P + "validation-error"],
  "GET /books/abc?x=1": [422, P + "validation-error"], "GET /books?x=1&y=2": [422, P + "validation-error"],
  "POST /rentals?debug=1 + bookId 0": [422, P + "validation-error"],
};
for (const [k, [status, type]] of Object.entries(wantOrder)) {
  expect(`2-3 ${k}`, e2.order[k]?.status === status && e2.order[k]?.type === type, `${JSON.stringify(e2.order[k])}, 예상 ${status} ${type}`);
}
expect("2-3 항목 수", Object.keys(e2.order).length === Object.keys(wantOrder).length, Object.keys(e2.order).join(", "));
const loc = (errs) => errs.map((e) => e.pointer ?? e.parameter);
expect("2-3 주소와 쿼리", same(loc(e2.pathAndQuery), ["path.id", "query.x"]), JSON.stringify(e2.pathAndQuery));
expect("2-3 모르는 쿼리 둘", same(loc(e2.twoQueries), ["query.x", "query.y"]), JSON.stringify(e2.twoQueries));
expect("2-3 본문과 쿼리", same(loc(e2.bodyAndQuery), ["#/bookId", "query.debug"]), JSON.stringify(e2.bodyAndQuery));
expect("2-3 서로게이트", same(loc(e2.surrogate), ["#/%EF%BF%BD"]), JSON.stringify(e2.surrogate));
expect("2-2 오류 종류", same(e2.multi.body.errors.map((e) => e.code), ["invalid_type", "invalid_format", "too_big", "unrecognized_keys"]), JSON.stringify(e2.multi.body.errors));

// 실험 3
log("\n## 실험 3-1. 모르는 칸 (cases/unknown_keys.ts). 입력 {title:'HTTP 완벽 가이드 2판', stock:999}, 저장된 책의 stock은 1");
const e31 = runJson(["cases/unknown_keys.ts"]);
for (const [k, v] of Object.entries(e31)) log(`${k}: ${JSON.stringify(v)}`);
expect("3-1 strip", e31["z.object(기본)"].afterUpdate?.stock === 1, JSON.stringify(e31["z.object(기본)"]));
expect("3-1 strict", e31["z.strictObject"].rejected?.[0]?.code === "unrecognized_keys", JSON.stringify(e31["z.strictObject"]));
expect("3-1 loose", e31["z.looseObject"].afterUpdate?.stock === 999, JSON.stringify(e31["z.looseObject"]));

log("\n## 실험 3-2. 글자를 숫자로 바꾸는 네 방법 (cases/coerce.ts)");
const e32 = runJson(["cases/coerce.ts"]);
const cols = ["z.number()", "z.coerce.number()", "z.coerce.number().int().min(1)", "정규식 + transform"];
log(`| 입력 | ${cols.join(" | ")} |`);
log(`|---|${cols.map(() => "---").join("|")}|`);
for (const row of e32.table) log(`| \`${row.input}\` | ${cols.map((c) => row[c]).join(" | ")} |`);
log(`Fastify가 넘긴 쿼리 모양: ${JSON.stringify(e32.shapes)}`);
log(`이 단계 서버 GET /books 상태 코드: ${JSON.stringify(e32.listStatus)}`);
// 표 전체를 예상과 맞춘다. 값은 [z.number(), z.coerce.number(), coerce+int+min(1), 정규식+transform]의 결과다.
const R = (c) => `거절(${c})`;
const wantTable = {
  '"3"': [R("invalid_type"), "통과 → 3", "통과 → 3", "통과 → 3"],
  '" 3 "': [R("invalid_type"), "통과 → 3", "통과 → 3", R("invalid_format")],
  '""': [R("invalid_type"), "통과 → 0", R("too_small"), R("invalid_format")],
  '" "': [R("invalid_type"), "통과 → 0", R("too_small"), R("invalid_format")],
  '"1e3"': [R("invalid_type"), "통과 → 1000", "통과 → 1000", R("invalid_format")],
  '"0x10"': [R("invalid_type"), "통과 → 16", "통과 → 16", R("invalid_format")],
  '"3.0"': [R("invalid_type"), "통과 → 3", "통과 → 3", R("invalid_format")],
  '"12abc"': [R("invalid_type"), R("invalid_type"), R("invalid_type"), R("invalid_format")],
  '"Infinity"': [R("invalid_type"), R("invalid_type"), R("invalid_type"), R("invalid_format")],
  null: [R("invalid_type"), "통과 → 0", R("too_small"), R("invalid_type")],
  true: [R("invalid_type"), "통과 → 1", "통과 → 1", R("invalid_type")],
  "[5]": [R("invalid_type"), "통과 → 5", "통과 → 5", R("invalid_type")],
  3: [ "통과 → 3", "통과 → 3", "통과 → 3", R("invalid_type")],
};
expect("3-2 줄 수", e32.table.length === Object.keys(wantTable).length, `${e32.table.length}줄`);
for (const row of e32.table) {
  const want = wantTable[row.input];
  expect(`3-2 ${row.input}`, want !== undefined && same(cols.map((c) => row[c]), want), `${JSON.stringify(cols.map((c) => row[c]))}, 예상 ${JSON.stringify(want)}`);
}
expect("3-2 쿼리 모양", same(e32.shapes, { "page=2": { page: "2" }, "page=2&page=3": { page: ["2", "3"] }, "page=": { page: "" }, "available=true": { available: "true" } }), JSON.stringify(e32.shapes));
expect("3-2 목록 상태 코드", same(e32.listStatus, { "page=2": 200, "page=2&page=3": 422, "page=": 422, "page=1e3": 422, "size=101": 422 }), JSON.stringify(e32.listStatus));

// 실험 4
log("\n## 실험 4. 업무 규칙을 스키마에 둔 나쁜 예와 도메인에 둔 바른 예 (cases/placement.ts)");
const e4 = runJson(["cases/placement.ts"]);
log("두 설계 모두 읽기 5ms와 쓰기 5ms를 기다린다. 다른 것은 규칙을 확인하는 곳뿐이다.");
log(`4-1. 남은 1권에 동시 요청 2개, ${e4.rounds}번: 나쁜 예는 둘 다 통과 ${e4.mixed.bothPassed}번·남은 권수 음수 ${e4.mixed.negativeStock}번 / 바른 예는 대여 1건과 out_of_stock 1건 ${e4.good.oneRentedOneOutOfStock}번·남은 권수 0 ${e4.good.stockZero}번`);
log(`4-2. 남은 0권 책을 일괄 등록 작업으로 2건: 나쁜 예 남은 권수 ${e4.batch.mixedStockAfter} / 바른 예 ${JSON.stringify(e4.batch.goodKinds)}, 남은 권수 ${e4.batch.goodStockAfter}`);
log(`4-3. 나쁜 예의 스키마를 처리 함수에 연결하고 남은 0권 책을 HTTP로 대여: ${e4.zeroStockHttp.status} ${e4.zeroStockHttp.type}, errors ${JSON.stringify(e4.zeroStockHttp.errors)} (바른 예는 실험 2-3의 409 out-of-stock)`);
log(`4-4. 비동기 refine이 든 스키마를 safeParse(동기)로 부르면: refine까지 가는 값은 ${e4.syncCall.reachesRefine} / 앞의 타입 오류로 refine을 건너뛰는 값은 ${e4.syncCall.typeErrorFirst}`);
expect("4-1 나쁜 예", e4.mixed.negativeStock >= 1, JSON.stringify(e4.mixed));
expect("4-1 바른 예", e4.good.oneRentedOneOutOfStock === e4.rounds && e4.good.stockZero === e4.rounds, JSON.stringify(e4.good));
expect("4-2", e4.batch.mixedStockAfter === -2 && same(e4.batch.goodKinds, ["out_of_stock", "out_of_stock"]) && e4.batch.goodStockAfter === 0, JSON.stringify(e4.batch));
expect("4-3", e4.zeroStockHttp.status === 422 && e4.zeroStockHttp.errors?.[0]?.code === "custom", JSON.stringify(e4.zeroStockHttp));
expect("4-4", /parseAsync/.test(e4.syncCall.reachesRefine) && e4.syncCall.typeErrorFirst === "실패 결과(오류 1개)", JSON.stringify(e4.syncCall));

// 실험 5
log("\n## 실험 5. 책 배열 검증 비용 (cases/cost.ts). 방식마다 별도 프로세스 3번, 각 프로세스는 5번 데운 뒤 15번 잰 중앙값. 표의 값은 3번의 중앙값(ms)");
log("hand와 ajv는 첫 오류에서 멈춘다. zod와 ajv-all은 오류를 모두 모은다. ajv는 같은 Zod 스키마를 z.toJSONSchema로 바꿔(변환) 컴파일했다.");
log("하는 일이 같지는 않다. zod는 검사한 결과 객체를 새로 만들고, hand와 ajv는 통과 여부만 본다. 오류를 응답으로 바꾸는 비용은 재지 않았다.");
log("데이터: 모두 맞음, 모두 틀림(모든 책의 stock이 글자 \"0\"–\"4\"), 끝 하나 틀림(마지막 책만 stock이 글자).");
log("'처음 한 번'은 프로세스에서 처음 검사한 시간이다. ajv의 변환과 컴파일(인스턴스 생성 포함)은 따로 적는다. 0은 소수 둘째 자리에서 반올림한 값이다.");
const kinds = ["hand", "zod", "zod-jitless", "ajv", "ajv-all"];
log("| 항목 수 | 데이터 | 방식 | 결과 | 오류 수 | 변환 | 컴파일 | 처음 한 번 | 데운 뒤 중앙값 |");
log("|---|---|---|---|---|---|---|---|---|");
const DATA_NAME = { valid: "모두 맞음", invalid: "모두 틀림", "last-invalid": "끝 하나 틀림" };
const costRows = {};
for (const n of [100, 10000]) {
  for (const dataKind of ["valid", "invalid", "last-invalid"]) {
    for (const k of kinds) {
      const runs = [0, 1, 2].map(() => runJson(["cases/cost.ts", k, String(n), dataKind]));
      const row = {
        result: runs[0].result,
        errors: runs[0].errors,
        convertMs: median(runs.map((r) => r.convertMs)),
        compileMs: median(runs.map((r) => r.compileMs)),
        firstMs: median(runs.map((r) => r.firstMs)),
        medianMs: median(runs.map((r) => r.medianMs)),
        all: runs.map((r) => r.medianMs),
      };
      costRows[`${n}-${dataKind}-${k}`] = row;
      log(`| ${n.toLocaleString("en-US")} | ${DATA_NAME[dataKind]} | ${k} | ${row.result ? "통과" : "거절"} | ${row.errors} | ${k.startsWith("ajv") ? row.convertMs : "-"} | ${k.startsWith("ajv") ? row.compileMs : "-"} | ${row.firstMs} | ${row.medianMs} (회차별 ${row.all.join(", ")}) |`);
      expect(`5 ${n}-${dataKind}-${k} 답`, runs.every((r) => r.result === (dataKind === "valid")), JSON.stringify(runs.map((r) => r.result)));
      const collectsAll = k === "zod" || k === "zod-jitless" || k === "ajv-all";
      const wantErrors = dataKind === "valid" ? 0 : dataKind === "invalid" && collectsAll ? n : 1;
      expect(`5 ${n}-${dataKind}-${k} 오류 수`, runs.every((r) => r.errors === wantErrors), `${JSON.stringify(runs.map((r) => r.errors))}, 예상 ${wantErrors}`);
    }
  }
}
const ratio = (a, b) => (costRows[a].medianMs / costRows[b].medianMs).toFixed(1);
log(`관찰(판정하지 않음): 10,000개 모두 맞음에서 zod/ajv ${ratio("10000-valid-zod", "10000-valid-ajv")}배, zod-jitless/zod ${ratio("10000-valid-zod-jitless", "10000-valid-zod")}배, zod/hand ${ratio("10000-valid-zod", "10000-valid-hand")}배.`);
log(`관찰(판정하지 않음): 10,000개 모두 틀림에서 zod/ajv-all ${ratio("10000-invalid-zod", "10000-invalid-ajv-all")}배. 끝 하나 틀림에서 zod/ajv ${ratio("10000-last-invalid-zod", "10000-last-invalid-ajv")}배.`);

if (problems.length > 0) {
  console.error(`\n기준을 벗어난 결과 ${problems.length}개. results.txt를 쓰지 않는다.`);
  for (const p of problems) console.error(`- ${p}`);
  process.exit(1);
}
writeFileSync(join(here, "results.txt"), lines.join("\n") + "\n", "utf8");
console.log("\nresults.txt에 기록함");
