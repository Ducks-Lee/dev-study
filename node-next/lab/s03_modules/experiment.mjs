// 3단계 실험을 한 번에 돌리고 결과를 results.txt에 남긴다.
// 실행: npm run experiment (이 폴더에서). 필요한 것: Node.js 24 이상, npm 11 이상, npm ci, 인터넷(npm 저장소).
//
// 실험 2와 3은 운영체제 임시 폴더에 작은 프로젝트를 만들어 npm install, npm ci, npm audit을 실제로 돌린다.
// 끝나면 임시 폴더를 지운다. 이 저장소의 파일은 results.txt 말고는 바꾸지 않는다.
// 결과가 기준과 다르거나 명령이 예상과 다르게 실패하면 results.txt를 쓰지 않고 종료 코드 1로 끝난다.
// 결과에는 임시 폴더 경로(사용자 이름이 들어 있음)를 남기지 않는다.
// npm은 이 컴퓨터의 사용자·전역 npm 설정과 환경 변수를 그대로 물려받는다. 쓰인 저장소 주소는 results.txt에 적는다.
// 실험 3-2의 결론은 "기록된 npm 버전으로, 로컬 묶음 파일(file:)로 설치한 패키지의 postinstall"에 한정된다.
import { spawnSync } from "node:child_process";
import { existsSync, lstatSync, realpathSync, mkdtempSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync, appendFileSync, mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { lockFitsRange, matchingVersions, newestInRange } from "./src/ranges.ts";

const here = import.meta.dirname;
const lines = [];
const problems = [];
const temps = [];
const log = (s = "") => {
  console.log(s);
  lines.push(s);
};
function expect(label, ok, detail) {
  if (!ok) problems.push(`${label}: ${detail}`);
}

// npm은 Windows에서 npm.cmd라서 셸 없이 바로 실행하기 어렵다. npm 본체(npm-cli.js)를 node로 실행한다.
const npmCli = process.env.npm_execpath?.endsWith("npm-cli.js")
  ? process.env.npm_execpath
  : join(dirname(process.execPath), "node_modules", "npm", "bin", "npm-cli.js");
if (!existsSync(npmCli)) throw new Error(`npm 본체를 찾지 못함. npm run experiment로 실행한다.`);

function npm(cwd, args) {
  const r = spawnSync(process.execPath, [npmCli, ...args, "--no-fund", "--no-update-notifier"], {
    cwd,
    encoding: "utf8",
    timeout: 180_000,
  });
  if (r.error) throw new Error(`npm ${args.join(" ")} 실행 실패: ${r.error.message}`);
  return { code: r.status, out: r.stdout + r.stderr };
}
function npmOk(cwd, args) {
  const r = npm(cwd, args);
  if (r.code !== 0) throw new Error(`npm ${args.join(" ")} 실패(종료 코드 ${r.code}):\n${r.out}`);
  return r.out;
}
function node(file) {
  const r = spawnSync(process.execPath, [join(here, "cases", file)], { encoding: "utf8", timeout: 60_000 });
  const last = r.stdout.trim().split("\n").at(-1) ?? "";
  return { code: r.status, signal: r.signal, out: last, stderr: r.stderr };
}
// 표준 오류에서 pattern에 맞는 첫 줄을 찾는다. 결과 파일에 남길 때 줄 앞의 프로세스 번호는 뺀다.
function findLine(text, pattern) {
  return (text.split("\n").find((l) => pattern.test(l)) ?? "").replace(/\(node:\d+\) /, "").trim();
}
function tempProject(pkg) {
  const dir = mkdtempSync(join(tmpdir(), "nn-s03-"));
  temps.push(dir);
  writeFileSync(join(dir, "package.json"), JSON.stringify(pkg, null, 2));
  return dir;
}
const readJson = (p) => JSON.parse(readFileSync(p, "utf8"));
const lockVersion = (dir, name) => readJson(join(dir, "package-lock.json")).packages[`node_modules/${name}`]?.version;
const installedVersion = (dir, name) => readJson(join(dir, "node_modules", name, "package.json")).version;
function setDep(dir, name, range) {
  const p = readJson(join(dir, "package.json"));
  p.dependencies[name] = range;
  writeFileSync(join(dir, "package.json"), JSON.stringify(p, null, 2));
}
function sizeKib(p) {
  let total = 0;
  const walk = (q) => {
    const st = lstatSync(q);
    if (st.isDirectory()) for (const e of readdirSync(q)) walk(join(q, e));
    else total += st.size;
  };
  walk(p);
  return Math.round(total / 1024);
}
// node_modules 안의 패키지 수(폴더마다 package.json이 있는 곳). 중첩된 node_modules도 센다.
function countPackages(nm) {
  let n = 0;
  const walk = (dir) => {
    for (const e of readdirSync(dir)) {
      if (e.startsWith(".")) continue;
      const p = join(dir, e);
      if (e.startsWith("@")) {
        walk(p);
        continue;
      }
      if (existsSync(join(p, "package.json"))) n++;
      if (existsSync(join(p, "node_modules"))) walk(join(p, "node_modules"));
    }
  };
  walk(nm);
  return n;
}

try {
  log(`실행 시각: ${new Date().toISOString()}`);
  log(`환경: Node.js ${process.version}, npm ${npmOk(here, ["--version"]).trim()}, ${process.platform}-${process.arch}, 저장소 ${npmOk(here, ["config", "get", "registry"]).trim()}`);
  log();

  // ── 실험 1. ESM과 CommonJS ─────────────────────────────────────
  log("## 실험 1. ESM과 CommonJS");
  const rows = [
    // [번호, 설명, 파일, 실패해야 하는 오류(없으면 성공해야 함), 성공할 때 나와야 하는 경고]
    ["1-1", "ESM이 CommonJS를 이름으로 가져옴(이름이 코드에 보임)", "interop/esm-named-static.mjs"],
    ["1-1", "ESM이 CommonJS를 이름으로 가져옴(실행 중에 만든 객체)", "interop/esm-named-dynamic.mjs", /SyntaxError: Named export 'findBook' not found/],
    ["1-1", "ESM이 같은 CommonJS를 기본값으로 가져옴", "interop/esm-default-dynamic.mjs"],
    ["1-2", "CommonJS가 ESM을 require", "interop/cjs-requires-esm.cjs"],
    ["1-2", "CommonJS가 맨 위에서 기다리는 ESM을 require", "interop/cjs-requires-tla.cjs", /Error \[ERR_REQUIRE_ASYNC_MODULE\]/],
    ["1-2", "CommonJS가 맨 위에서 기다리는 ESM을 import()", "interop/cjs-imports-tla.cjs"],
    ["1-3", '"type" 없음 + import 문법 .js', "type-field/none/esm-syntax.js", null, /MODULE_TYPELESS_PACKAGE_JSON/],
    ["1-3", '"type" 없음 + require 문법 .js', "type-field/none/cjs-syntax.js"],
    ["1-3", '"type": "module" + import 문법 .js', "type-field/module/esm-syntax.js"],
    ["1-3", '"type": "module" + require 문법 .js', "type-field/module/cjs-syntax.js", /ReferenceError: require is not defined in ES module scope/],
    ["1-3", '"type": "commonjs" + import 문법 .js', "type-field/commonjs/esm-syntax.js", /SyntaxError: Cannot use import statement outside a module/],
    ["1-3", '"type": "commonjs" + require 문법 .js', "type-field/commonjs/cjs-syntax.js"],
    ["1-4", "ESM 모듈 캐시", "cache/main.mjs"],
    ["1-4", "CommonJS 모듈 캐시", "cache/main.cjs"],
    ["1-5", "CommonJS 순환 참조", "cycle/main.cjs", null, /circular dependency/],
    ["1-5", "ESM 순환 참조", "cycle/main.mjs"],
  ];
  for (const [id, label, file, wantError, wantWarning] of rows) {
    const r = node(file);
    if (wantError) {
      const line = findLine(r.stderr, wantError);
      expect(`실험 ${id} ${label}`, r.code === 1 && r.signal === null && line !== "", `종료 코드 ${r.code}, 기대한 오류 ${wantError} ${line ? "있음" : "없음"}`);
      log(`[${id}] ${label}: 실패(종료 코드 ${r.code})`);
      log(`      오류 ${line.slice(0, 160)}`);
    } else {
      expect(`실험 ${id} ${label}`, r.code === 0 && r.out.startsWith("{"), `종료 코드 ${r.code}`);
      log(`[${id}] ${label}: 실행됨`);
      log(`      출력 ${r.out}`);
      if (wantWarning) {
        const line = findLine(r.stderr, wantWarning);
        expect(`실험 ${id} ${label} 경고`, line !== "", `경고 ${wantWarning} 없음`);
        log(`      경고 ${line.slice(0, 160)}`);
      }
    }
  }
  const esmCache = JSON.parse(node("cache/main.mjs").out);
  expect("실험 1-4 ESM 캐시", esmCache.loadsAfterSameImports === 1 && esmCache.loadsAfterFresh === 2, JSON.stringify(esmCache));
  const cjsCycle = JSON.parse(node("cycle/main.cjs").out);
  expect("실험 1-5 CommonJS 순환", cjsCycle.rentalSawMax === "undefined" && cjsCycle.rentalLaterMax === "undefined", JSON.stringify(cjsCycle));
  log();

  // ── 실험 2-1. 버전 범위 ─────────────────────────────────────
  log("## 실험 2-1. 버전 범위와 실제 ms 패키지 버전 목록");
  const msVersions = JSON.parse(npmOk(here, ["view", "ms", "versions", "--json"]));
  const stable = msVersions.filter((v) => !v.includes("-"));
  const tags = JSON.parse(npmOk(here, ["view", "ms", "dist-tags", "--json"]));
  log(`ms 버전 ${msVersions.length}개(미리 보기 버전 ${msVersions.length - stable.length}개 포함), 정식 버전 중 가장 높은 것 ${stable.at(-1)}, latest 태그 ${tags.latest}`);
  for (const range of ["2.0.0", "^2.0.0", "~2.0.0", "~2.1.0", "2.x", "*", ">=3.0.0-0"]) {
    const m = matchingVersions(range, msVersions);
    log(`  범위 ${range.padEnd(10)} 드는 버전 ${String(m.length).padStart(3)}개, 그중 가장 높은 버전 ${newestInRange(range, msVersions)}`);
  }
  expect("실험 2-1 캐럿", newestInRange("^2.0.0", msVersions) === "2.1.3", newestInRange("^2.0.0", msVersions));
  expect("실험 2-1 미리 보기 제외", !matchingVersions("*", msVersions).some((v) => v.includes("-")), "별표 범위에 미리 보기 버전이 들어감");
  log();

  // ── 실험 2-2. 잠금 파일, npm install, npm ci ─────────────────
  log("## 실험 2-2. 잠금 파일과 npm install, npm ci");
  const lockDir = tempProject({ name: "lock-demo", private: true, dependencies: { ms: "2.0.0" } });
  npmOk(lockDir, ["install", "--no-audit"]);
  log(`a. package.json "2.0.0"으로 npm install: 잠금 파일 ${lockVersion(lockDir, "ms")}`);
  setDep(lockDir, "ms", "^2.0.0");
  npmOk(lockDir, ["install", "--no-audit"]);
  const bLock = lockVersion(lockDir, "ms");
  log(`b. 범위를 "^2.0.0"으로 넓히고 npm install: 잠금 파일 ${bLock}, 설치된 것 ${installedVersion(lockDir, "ms")} (최신 2.1.3이 있어도 그대로)`);
  expect("실험 2-2 b", bLock === "2.0.0" && installedVersion(lockDir, "ms") === "2.0.0", `잠금 ${bLock}, 설치 ${installedVersion(lockDir, "ms")}`);
  appendFileSync(join(lockDir, "node_modules", "ms", "index.js"), "\n// 손으로 고친 줄\n");
  const cInstall = npmOk(lockDir, ["install", "--no-audit"]);
  const cKept = readFileSync(join(lockDir, "node_modules", "ms", "index.js"), "utf8").includes("손으로 고친 줄");
  npmOk(lockDir, ["ci", "--no-audit"]);
  const cAfterCi = readFileSync(join(lockDir, "node_modules", "ms", "index.js"), "utf8").includes("손으로 고친 줄");
  log(`c. node_modules/ms/index.js를 손으로 고친 뒤 npm install: "${cInstall.trim().split("\n").at(-1)}", 고친 줄 남음 ${cKept}`);
  log(`   이어서 npm ci: 고친 줄 남음 ${cAfterCi} (node_modules를 지우고 잠금 파일대로 다시 깖)`);
  expect("실험 2-2 c", cKept && !cAfterCi, `install 뒤 ${cKept}, ci 뒤 ${cAfterCi}`);
  setDep(lockDir, "ms", "^2.1.0");
  const lockBefore = readFileSync(join(lockDir, "package-lock.json"), "utf8");
  const dCi = npm(lockDir, ["ci", "--no-audit"]);
  const dLockSame = readFileSync(join(lockDir, "package-lock.json"), "utf8") === lockBefore;
  const dReason = dCi.out.split("\n").find((l) => l.includes("Invalid:"))?.replace("npm error ", "") ?? "";
  log(`d. 범위를 "^2.1.0"으로 올리고 npm ci: 종료 코드 ${dCi.code}, 잠금 파일 그대로 ${dLockSame}`);
  log(`   ${dReason} (lockFitsRange("2.0.0", "^2.1.0") = ${lockFitsRange("2.0.0", "^2.1.0")})`);
  expect("실험 2-2 d", dCi.code !== 0 && dLockSame && /EUSAGE/.test(dCi.out), `종료 코드 ${dCi.code}`);
  npmOk(lockDir, ["install", "--no-audit"]);
  log(`e. 같은 상태에서 npm install: 잠금 파일 ${lockVersion(lockDir, "ms")}로 고쳐 씀`);
  expect("실험 2-2 e", lockVersion(lockDir, "ms") === "2.1.3", lockVersion(lockDir, "ms"));
  log();

  // ── 실험 2-3. 의존 나무, 중첩, 크기 ─────────────────────────
  log("## 실험 2-3. dependencies와 devDependencies, 중첩 설치, 크기");
  const treeDir = tempProject({
    name: "tree-demo",
    private: true,
    dependencies: { debug: "2.6.9", ms: "^2.1.0" },
    devDependencies: { typescript: "7.0.2", "@types/node": "24.19.4" },
  });
  npmOk(treeDir, ["install", "--no-audit"]);
  const nm = join(treeDir, "node_modules");
  const nested = join(nm, "debug", "node_modules", "ms");
  log(`전부 설치: 패키지 ${countPackages(nm)}개, node_modules ${sizeKib(nm)}KiB`);
  log(`  맨 위 ms ${installedVersion(treeDir, "ms")}, debug 안에 중첩된 ms ${existsSync(nested) ? readJson(join(nested, "package.json")).version : "없음"}`);
  const tsPlatform = readdirSync(join(nm, "@typescript"));
  const lockPkgs = Object.keys(readJson(join(treeDir, "package-lock.json")).packages).filter((k) => k.includes("@typescript/"));
  log(`  typescript 7.0.2: 잠금 파일에 운영체제별 실행 파일 패키지 ${lockPkgs.length}개가 적혀 있고, 실제로 깔린 것은 ${tsPlatform.join(", ")}(${sizeKib(join(nm, "@typescript"))}KiB)`);
  expect("실험 2-3 중첩", existsSync(nested) && readJson(join(nested, "package.json")).version === "2.0.0", "debug 안에 ms 2.0.0이 없음");
  rmSync(nm, { recursive: true, force: true });
  npmOk(treeDir, ["ci", "--omit=dev", "--no-audit"]);
  log(`npm ci --omit=dev: 패키지 ${countPackages(nm)}개(맨 위 ${readdirSync(nm).filter((e) => !e.startsWith(".")).join(", ")}와 debug 안의 ms), node_modules ${sizeKib(nm)}KiB`);
  const top = readdirSync(nm).filter((e) => !e.startsWith(".")).sort().join(",");
  expect("실험 2-3 omit=dev", top === "debug,ms" && existsSync(nested), `맨 위 ${top}, 중첩 ms ${existsSync(nested)}`);
  log();

  // ── 실험 3-1. npm audit ───────────────────────────────────
  log("## 실험 3-1. npm audit (minimist 1.2.5, 알려진 취약점이 있는 옛 버전)");
  for (const range of ["1.2.5", "^1.2.5"]) {
    const dir = tempProject({ name: "audit-demo", private: true, dependencies: { minimist: "1.2.5" } });
    npmOk(dir, ["install", "--no-audit"]);
    if (range !== "1.2.5") {
      setDep(dir, "minimist", range);
      npmOk(dir, ["install", "--no-audit"]);
    }
    const audit = JSON.parse(npm(dir, ["audit", "--json"]).out);
    const v = audit.vulnerabilities.minimist;
    const adv = v.via.find((x) => typeof x === "object");
    const ghsa = adv.url.split("/").at(-1);
    log(`package.json "${range}", 잠금 파일 ${lockVersion(dir, "minimist")}: 취약점 ${audit.metadata.vulnerabilities.total}개(${v.severity}), ${adv.title}(${ghsa}), 영향 범위 ${adv.range}`);
    expect("실험 3-1 공지", ghsa === "GHSA-xvch-5gv4-984h", ghsa);
    const fix = npm(dir, ["audit", "fix"]);
    log(`  npm audit fix 종료 코드 ${fix.code}`);
    const after = JSON.parse(npm(dir, ["audit", "--json"]).out).metadata.vulnerabilities.total;
    log(`  npm audit fix 뒤: 잠금 파일 ${lockVersion(dir, "minimist")}, package.json "${readJson(join(dir, "package.json")).dependencies.minimist}", 남은 취약점 ${after}개`);
    if (range === "1.2.5") {
      expect("실험 3-1 고정 버전", after === 1, `남은 취약점 ${after}`);
      const forceRun = npm(dir, ["audit", "fix", "--force"]);
      const forced = JSON.parse(npm(dir, ["audit", "--json"]).out).metadata.vulnerabilities.total;
      const forcedRange = readJson(join(dir, "package.json")).dependencies.minimist;
      expect("실험 3-1 --force", forceRun.code === 0 && forced === 0 && forcedRange !== "1.2.5", `종료 코드 ${forceRun.code}, 남은 ${forced}, 범위 ${forcedRange}`);
      log(`  npm audit fix --force 뒤: 잠금 파일 ${lockVersion(dir, "minimist")}, package.json "${readJson(join(dir, "package.json")).dependencies.minimist}", 남은 취약점 ${forced}개`);
    } else {
      expect("실험 3-1 캐럿 범위", after === 0, `남은 취약점 ${after}`);
    }
  }
  log();

  // ── 실험 3-2. 설치 스크립트 ───────────────────────────────
  log("## 실험 3-2. 설치 스크립트(postinstall)가 실행되는가 (fixtures/fake-hook)");
  const packDir = mkdtempSync(join(tmpdir(), "nn-s03-pack-"));
  temps.push(packDir);
  npmOk(join(here, "cases", "fixtures", "fake-hook"), ["pack", "--pack-destination", packDir]);
  const tgz = join(packDir, "fake-hook-1.0.0.tgz");
  // [설명, 덧붙일 옵션, allowScripts, 기대: 종료 코드, 오류 코드, 스크립트 실행, 경고]
  const hookCases = [
    ["기본값", [], undefined, { code: 0, err: undefined, ran: true, warned: true }],
    ["--ignore-scripts", ["--ignore-scripts"], undefined, { code: 0, err: undefined, ran: false, warned: false }],
    ["--strict-allow-scripts", ["--strict-allow-scripts"], undefined, { code: 1, err: "ESTRICTALLOWSCRIPTS", ran: false, warned: false }],
    ['package.json allowScripts { "fake-hook": false }', [], { "fake-hook": false }, { code: 0, err: undefined, ran: true, warned: true }],
  ];
  for (const [label, flags, allow, want] of hookCases) {
    const pkg = { name: "hook-demo", private: true, dependencies: { "fake-hook": `file:${tgz.replaceAll("\\", "/")}` } };
    if (allow) pkg.allowScripts = allow;
    const dir = tempProject(pkg);
    const r = npm(dir, ["install", "--no-audit", ...flags]);
    const ran = existsSync(join(dir, "postinstall-ran.txt"));
    const warned = /not yet covered by allowScripts/.test(r.out);
    const errCode = r.out.match(/npm error code (\w+)/)?.[1];
    const envCount = ran ? readFileSync(join(dir, "postinstall-ran.txt"), "utf8").trim() : "";
    const got = { code: r.code, err: errCode, ran, warned };
    expect(`실험 3-2 ${label}`, JSON.stringify(got) === JSON.stringify(want), `결과 ${JSON.stringify(got)}, 기대 ${JSON.stringify(want)}`);
    log(`  ${label}: 종료 코드 ${r.code}${errCode ? `(${errCode})` : ""}, 스크립트 실행 ${ran ? `됨(스크립트가 읽을 수 있던 환경 변수 ${envCount}개)` : "안 됨"}, 경고 ${warned ? "있음" : "없음"}`);
  }
  log();

  // ── 실험 4. npm workspaces ────────────────────────────────
  log("## 실험 4. npm workspaces (한 저장소에 패키지 두 개)");
  const ws = tempProject({ name: "library-mono", private: true, workspaces: ["packages/*"] });
  for (const [name, pkg, code] of [
    ["domain", { name: "@nn/domain", version: "1.0.0", main: "index.js" }, "module.exports = { MAX_RENTALS: 3 };\n"],
    ["api", { name: "@nn/api", version: "1.0.0", dependencies: { "@nn/domain": "1.0.0", ms: "^2.1.0" } }, 'console.log(JSON.stringify(require("@nn/domain")));\n'],
  ]) {
    mkdirSync(join(ws, "packages", name), { recursive: true });
    writeFileSync(join(ws, "packages", name, "package.json"), JSON.stringify(pkg));
    writeFileSync(join(ws, "packages", name, "index.js"), code);
  }
  npmOk(ws, ["install", "--no-audit"]);
  const link = lstatSync(join(ws, "node_modules", "@nn", "domain")).isSymbolicLink();
  const locks = ["", "packages/domain", "packages/api"].filter((p) => existsSync(join(ws, p, "package-lock.json")));
  const linkTarget = realpathSync(join(ws, "node_modules", "@nn", "domain")) === realpathSync(join(ws, "packages", "domain"));
  const runApi = () => {
    const r = spawnSync(process.execPath, [join(ws, "packages", "api", "index.js")], { encoding: "utf8" });
    if (r.status !== 0) throw new Error(`api 실행 실패(종료 코드 ${r.status}): ${r.stderr}`);
    return r.stdout.trim();
  };
  const before = runApi();
  writeFileSync(join(ws, "packages", "domain", "index.js"), "module.exports = { MAX_RENTALS: 5 };\n");
  const after = runApi();
  log(`  node_modules/@nn/domain이 packages/domain을 가리키는 링크인가: ${link && linkTarget}`);
  log(`  잠금 파일 위치: ${locks.map((p) => (p || "맨 위") + "/package-lock.json").join(", ")}`);
  log(`  api를 새 프로세스로 실행해 읽은 값: 고치기 전 ${before}, domain/index.js를 고친 뒤(다시 설치하지 않음) ${after}`);
  expect("실험 4", link && linkTarget && locks.length === 1 && locks[0] === "" && JSON.parse(before).MAX_RENTALS === 3 && JSON.parse(after).MAX_RENTALS === 5, `링크 ${link}/${linkTarget}, 잠금 파일 ${locks}, ${before} → ${after}`);
} catch (e) {
  problems.push(`실행 실패: ${e.message}`);
} finally {
  for (const d of temps) rmSync(d, { recursive: true, force: true });
}

if (problems.length) {
  console.error("\n기준을 벗어난 결과가 있어 results.txt를 쓰지 않았다:");
  for (const p of problems) console.error(`- ${p}`);
  process.exit(1);
}
writeFileSync(join(here, "results.txt"), lines.join("\n") + "\n");
console.log("\nresults.txt에 기록함");
