import { test } from "node:test";
import assert from "node:assert/strict";
import { lockFitsRange, matchingVersions, newestInRange, rangesOverlap } from "../src/ranges.ts";

// ms 패키지의 실제 버전 일부(2026-12-05에 npm view ms versions로 확인). 시험은 이 목록만 쓰고 인터넷에 묻지 않는다.
const MS = ["0.7.3", "1.0.0", "2.0.0", "2.1.0", "2.1.1", "2.1.2", "2.1.3", "3.0.0-beta.2", "3.0.0-canary.202508261828"];

test("캐럿 범위는 첫 번째 0이 아닌 자리를 고정한다: ^2.0.0은 2.x 전부, 3.0.0 미리 보기는 빠진다", () => {
  assert.deepEqual(matchingVersions("^2.0.0", MS), ["2.0.0", "2.1.0", "2.1.1", "2.1.2", "2.1.3"]);
});

test("물결 범위는 가운데 자리까지 고정한다: 2.0.0 물결은 2.0.x만", () => {
  assert.deepEqual(matchingVersions("~2.0.0", MS), ["2.0.0"]);
  assert.deepEqual(matchingVersions("~2.1.0", MS), ["2.1.0", "2.1.1", "2.1.2", "2.1.3"]);
});

test("0.x 버전의 캐럿은 가운데 자리까지만 넓어진다", () => {
  assert.deepEqual(matchingVersions("^0.2.3", ["0.2.3", "0.2.9", "0.3.0", "1.0.0"]), ["0.2.3", "0.2.9"]);
});

test("범위에 드는 가장 높은 버전을 계산한다(npm의 실제 선택은 latest 태그가 먼저)", () => {
  assert.equal(newestInRange("^2.0.0", MS), "2.1.3");
  assert.equal(newestInRange("2.0.0", MS), "2.0.0");
  assert.equal(newestInRange("^4.0.0", MS), null);
});

test("잠금 파일 버전이 범위를 벗어나면 npm ci가 멈추는 조건과 같다", () => {
  assert.equal(lockFitsRange("2.0.0", "^2.0.0"), true);
  assert.equal(lockFitsRange("2.0.0", "^2.1.0"), false);
  assert.equal(lockFitsRange("2.1.3", "2.1.2"), false);
});

test("debug@2.6.9가 원하는 ms 2.0.0과 내가 원하는 ^2.1.0은 겹치지 않는다", () => {
  assert.equal(rangesOverlap("2.0.0", "^2.1.0"), false);
  assert.equal(rangesOverlap("^2.0.0", "^2.1.0"), true);
});
