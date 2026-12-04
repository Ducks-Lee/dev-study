// 1단계 실험을 한 번에 돌리고 결과를 results.txt에 남긴다.
// 실행: npm run experiment (이 폴더에서)
// 필요한 것: Node.js 24 이상, npm ci, javac(없으면 Java 비교는 건너뜀)
// Java 21 기능(switch 패턴)까지 확인하려면 S01_JAVA_HOME에 JDK 21 이상 폴더를 준다.
//
// 결과가 예상과 다르거나 명령 실행 자체가 실패하면 results.txt를 쓰지 않고 종료 코드 1로 끝난다.
import { spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const here = import.meta.dirname;
const lines = [];
const problems = [];
const log = (s = "") => {
  console.log(s);
  lines.push(s);
};

// 명령을 실행한다. 명령을 찾지 못했거나 신호로 죽었으면 바로 실패로 본다.
function run(cmd, args) {
  const r = spawnSync(cmd, args, { cwd: here, encoding: "utf8" });
  if (r.error) throw new Error(`${cmd} 실행 실패: ${r.error.message}`);
  if (r.signal) throw new Error(`${cmd}가 신호 ${r.signal}로 끝남`);
  return { code: r.status, out: `${r.stdout ?? ""}${r.stderr ?? ""}`.trim() };
}

// 결과가 예상과 같은지 확인한다. 다르면 모아 두었다가 끝에서 실패로 끝낸다.
function expect(label, actual, expected) {
  if (actual !== expected) problems.push(`${label}: 예상 ${JSON.stringify(expected)}, 실제 ${JSON.stringify(actual)}`);
}

// npx를 거치지 않고 설치된 tsc를 node로 직접 실행한다. 운영체제마다 같은 방식으로 돈다.
const TSC = join(here, "node_modules", "typescript", "bin", "tsc");
if (!existsSync(TSC)) throw new Error("tsc가 없다. 이 폴더에서 npm ci를 먼저 실행한다.");

// tsconfig를 읽지 않고 같은 옵션으로 파일 하나만 검사한다. strict만 바꿔 가며 비교한다.
// tsc는 타입 오류가 없으면 종료 코드 0, 있으면 1이나 2를 낸다. 그 밖의 결과는 검사 자체의 실패로 본다.
function tsc(file, strict) {
  const args = [TSC, "--ignoreConfig", "--noEmit", "--module", "nodenext", "--target", "es2024",
    "--allowImportingTsExtensions", "--types", ""];
  if (strict !== undefined) args.push("--strict", String(strict));
  args.push(file);
  const r = run("node", args);
  const errors = r.out.split("\n").filter((l) => /error TS\d+/.test(l)).map((l) => l.trim());
  const ok = (r.code === 0 && errors.length === 0) || ((r.code === 1 || r.code === 2) && errors.length > 0);
  if (!ok) throw new Error(`tsc ${file} 검사 실패(종료 코드 ${r.code}):\n${r.out}`);
  return errors;
}

// .ts 파일을 node로 실행한다(타입 지우기). 종료 코드 0이 아니면 실패로 본다.
function node(file) {
  const r = run("node", [file]);
  if (r.code !== 0) throw new Error(`node ${file} 실패(종료 코드 ${r.code}):\n${r.out}`);
  return r.out;
}

// javac로 컴파일해 본다. 결과물은 임시 폴더에 만들고 바로 지운다.
function javac(bin, file) {
  const outDir = mkdtempSync(join(tmpdir(), "nn-s01-"));
  try {
    const r = run(bin, ["-encoding", "UTF-8", "-d", outDir, file]);
    const first = r.out.split("\n").find((l) => l.includes("error")) ?? "(오류 없음)";
    return { code: r.code, first: first.replaceAll("\\", "/").trim() };
  } finally {
    rmSync(outDir, { recursive: true, force: true });
  }
}

function javacVersion(bin) {
  try {
    const r = run(bin, ["-version"]);
    const major = Number(r.out.match(/javac (\d+)/)?.[1] ?? 0);
    return r.code === 0 ? { out: r.out, major } : null;
  } catch {
    return null;
  }
}

const tsVersion = run("node", [TSC, "-v"]).out.replace("Version ", "");
log(`Node.js ${process.version}, TypeScript ${tsVersion}`);
const javacPath = "javac";
const java = javacVersion(javacPath);
const java21Path = process.env.S01_JAVA_HOME ? join(process.env.S01_JAVA_HOME, "bin", "javac") : null;
const java21 = java21Path ? javacVersion(java21Path) : null;
log(java ? `PATH의 ${java.out}` : "PATH에 javac 없음: Java 비교는 건너뜀");
log(java21 ? `S01_JAVA_HOME의 ${java21.out}` : "S01_JAVA_HOME 없음: Java 21 기능 비교는 건너뜀");
log();

log("## 실험 1. 구조적 타입");
const e1 = tsc("src/structural.ts");
log(`tsc src/structural.ts: 오류 ${e1.length}개`);
expect("실험 1 오류 수", e1.length, 0);
const r1 = node("cases/print_structural.ts");
log(`실행 결과: ${r1}`);
expect("실험 1 실행 결과", r1, '{"magazine":true,"studyRoom":true}');
const brand = tsc("cases/brand_mistake.ts");
log(`tsc cases/brand_mistake.ts(브랜드를 붙인 번호를 섞어 씀): 오류 ${brand.length}개`);
for (const e of brand) log(`  ${e}`);
expect("실험 1-2 오류 수", brand.length, 2);
const excess = tsc("cases/excess_property.ts");
log(`tsc cases/excess_property.ts(남는 속성이 있는 객체를 넘김): 오류 ${excess.length}개`);
for (const e of excess) log(`  ${e}`);
expect("실험 1-3 오류 수", excess.length, 1);
if (java) {
  const j = javac(javacPath, "java/Structural.java");
  log(`javac java/Structural.java: 종료 코드 ${j.code}, ${j.first}`);
  expect("실험 1 Java 종료 코드", j.code, 1);
}
log();

log("## 실험 2. strict와 실수 4개 (cases/null_mistakes.ts)");
for (const [label, s, want] of [["strict 켬", true, 4], ["strict 끔", false, 0], ["strict 안 적음(기본값)", undefined, 4]]) {
  const errors = tsc("cases/null_mistakes.ts", s);
  log(`${label}: 오류 ${errors.length}개`);
  for (const e of errors) log(`  ${e}`);
  expect(`실험 2 ${label}`, errors.length, want);
}
const r2 = node("cases/runtime_null.ts");
log(`strict를 끄고 통과한 코드를 실행(없는 책 99번, 오류를 잡아 출력): ${r2}`);
expect("실험 2-2 실행 결과", r2.startsWith("TypeError"), true);
log();

log("## 실험 3. 타입은 실행할 때 사라진다");
const e3 = tsc("cases/erase_demo.ts");
log(`tsc cases/erase_demo.ts: 오류 ${e3.length}개`);
expect("실험 3-1 오류 수", e3.length, 0);
const r3 = node("cases/erase_demo.ts");
log(`실행 결과(stock을 글자 "2"로 보냄): ${r3}`);
expect("실험 3-1 실행 결과", r3, '{"typeofStock":"string","stockAfterReturn":"21"}');
const te = tsc("cases/type_error_runs.ts");
log(`tsc cases/type_error_runs.ts: 오류 ${te.length}개`);
for (const e of te) log(`  ${e}`);
expect("실험 3-2 오류 수", te.length, 1);
const ter = node("cases/type_error_runs.ts");
log(`node cases/type_error_runs.ts: 종료 코드 0, 출력 ${ter}`);
expect("실험 3-2 실행 결과", ter, '{"sum1":"21","sum2":"31"}');
log();

log("## 실험 4. 유니온과 좁히기");
const e4 = tsc("src/rental.ts");
log(`tsc src/rental.ts: 오류 ${e4.length}개`);
expect("실험 4 오류 수", e4.length, 0);
const mc = tsc("cases/missing_case.ts");
log(`tsc cases/missing_case.ts(새 종류 overdue를 처리하지 않음): 오류 ${mc.length}개`);
for (const e of mc) log(`  ${e}`);
expect("실험 4-2 오류 수", mc.length, 1);
log(`실행 결과: ${node("cases/print_rental.ts")}`);
if (java21 && java21.major >= 21) {
  const ok = javac(java21Path, "java/RentalResult.java");
  log(`javac ${java21.major} java/RentalResult.java: 종료 코드 ${ok.code}`);
  expect("실험 4 Java 종료 코드", ok.code, 0);
  const miss = javac(java21Path, "java/MissingCase.java");
  log(`javac ${java21.major} java/MissingCase.java(새 종류 Overdue를 처리하지 않음): 종료 코드 ${miss.code}, ${miss.first}`);
  expect("실험 4-2 Java 종료 코드", miss.code, 1);
}

if (problems.length > 0) {
  console.error("\n예상과 다른 결과가 있어 results.txt를 쓰지 않았다:");
  for (const p of problems) console.error(`- ${p}`);
  process.exit(1);
}
writeFileSync(join(here, "results.txt"), lines.join("\n") + "\n", "utf8");
