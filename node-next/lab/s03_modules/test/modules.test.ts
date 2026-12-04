// 모듈 방식 실험 파일(cases/)을 실제 node로 실행해 결과를 확인한다. 인터넷은 쓰지 않는다.
import { test } from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { join } from "node:path";

const cases = join(import.meta.dirname, "..", "cases");
function run(file: string) {
  const r = spawnSync(process.execPath, [join(cases, file)], { encoding: "utf8" });
  const last = r.stdout.trim().split("\n").at(-1) ?? "";
  return { code: r.status, json: last.startsWith("{") ? JSON.parse(last) : null, stderr: r.stderr };
}

test("ESM은 CommonJS를 이름으로 가져올 수 있다: 내보내는 이름이 코드에 보일 때", () => {
  const r = run("interop/esm-named-static.mjs");
  assert.equal(r.code, 0);
  assert.equal(r.json.LIMIT, 3);
});

test("내보내는 객체를 실행 중에 만드는 CommonJS는 이름으로 못 가져오고, 기본값으로는 가져온다", () => {
  const named = run("interop/esm-named-dynamic.mjs");
  assert.equal(named.code, 1);
  assert.match(named.stderr, /SyntaxError: Named export 'findBook' not found/);
  const whole = run("interop/esm-default-dynamic.mjs");
  assert.equal(whole.code, 0);
  assert.equal(whole.json.title, "토지");
});

test("CommonJS의 require는 ESM을 불러온다. 단 맨 위에서 기다리는 ESM은 거절하고 import()는 된다", () => {
  assert.equal(run("interop/cjs-requires-esm.cjs").json.MAX_RENTALS, 3);
  const tla = run("interop/cjs-requires-tla.cjs");
  assert.equal(tla.code, 1);
  assert.match(tla.stderr, /ERR_REQUIRE_ASYNC_MODULE/);
  assert.equal(run("interop/cjs-imports-tla.cjs").json.MAX_RENTALS, 3);
});

test('package.json의 "type"이 .js 파일의 모듈 방식을 정한다', () => {
  assert.equal(run("type-field/module/esm-syntax.js").code, 0);
  const requireInEsm = run("type-field/module/cjs-syntax.js");
  assert.equal(requireInEsm.code, 1);
  assert.match(requireInEsm.stderr, /ReferenceError: require is not defined in ES module scope/);
  const importInCjs = run("type-field/commonjs/esm-syntax.js");
  assert.equal(importInCjs.code, 1);
  assert.match(importInCjs.stderr, /SyntaxError: Cannot use import statement outside a module/);
  assert.equal(run("type-field/commonjs/cjs-syntax.js").code, 0);
  const guessed = run("type-field/none/esm-syntax.js"); // "type"이 없으면 문법을 보고 ESM으로 다시 읽는다
  assert.equal(guessed.code, 0);
  assert.match(guessed.stderr, /MODULE_TYPELESS_PACKAGE_JSON/);
});

test("모듈은 처음 한 번만 실행되고 모두 같은 객체를 나눠 쓴다", () => {
  const esm = run("cache/main.mjs").json;
  assert.equal(esm.loadsAfterSameImports, 1);
  assert.equal(esm.searchSeesRentalAdd, 1);
  assert.equal(esm.loadsAfterFresh, 2); // 주소 뒤에 ?copy=2를 붙이면 다른 모듈로 보고 다시 실행한다
  assert.equal(esm.freshCopyBooks, 0);
  const cjs = run("cache/main.cjs").json;
  assert.equal(cjs.loadsBeforeDelete, 1);
  assert.equal(cjs.sameObject, true);
  assert.equal(cjs.loadsAfterDelete, 2);
});

test("순환 참조: CommonJS는 빈 객체를 보고 나중에도 그대로이며, ESM은 초기화 전 접근 오류를 낸다", () => {
  const cjs = run("cycle/main.cjs").json;
  assert.equal(cjs.rentalSawMax, "undefined");
  assert.deepEqual(cjs.rentalSawKeys, []);
  assert.equal(cjs.rentalLaterMax, "undefined"); // module.exports를 새 객체로 바꿔서, 나중에 읽어도 빈 객체 그대로
  assert.equal(cjs.memberMaxNow, 3);
  const esm = run("cycle/main.mjs").json;
  assert.match(esm.seenAtTop, /^ReferenceError/);
  assert.equal(esm.summary, "최대 3권");
});
