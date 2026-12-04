// 서버가 하는 일 두 종류를 흉내 낸다.
// ① 계산하는 일: CPU를 쓰는 동안 JavaScript 코드가 계속 돈다(spin, hashSync).
// ② 기다리는 일: 결과가 올 때까지 JavaScript 코드는 아무것도 하지 않는다(waitLikeDb, hashAsync의 대기).
import { pbkdf2, pbkdf2Sync } from "node:crypto";

// 비밀번호 해시에 쓰는 반복 횟수. 이 컴퓨터에서 한 번에 수십 ms가 걸리게 골랐다.
export const HASH_ITERATIONS = 200_000;
const SALT = "nn-s02-salt";

// 시계로 ms가 지날 때까지 CPU를 붙잡고 돈다. 이 동안 같은 이벤트 루프의 다른 JavaScript 코드(다른 요청 처리, 타이머 콜백)는 실행되지 않는다.
export function spin(ms: number): void {
  const end = performance.now() + ms;
  while (performance.now() < end) {
    // 일부러 아무것도 하지 않고 시간만 쓴다
  }
}

// 비밀번호 해시를 이벤트 루프 스레드에서 직접 계산한다. 끝날 때까지 돌아오지 않는다.
// 앞에 await를 붙여도 이 계산이 먼저 끝나야 하므로 막는 것은 똑같다.
export function hashSync(password: string): string {
  return pbkdf2Sync(password, SALT, HASH_ITERATIONS, 32, "sha256").toString("hex");
}

// 같은 계산을 libuv 스레드 묶음에 맡기고, 끝나면 이벤트 루프로 결과를 받는다.
export function hashAsync(password: string): Promise<string> {
  return new Promise((resolve, reject) => {
    pbkdf2(password, SALT, HASH_ITERATIONS, 32, "sha256", (err, key) => {
      if (err) reject(err);
      else resolve(key.toString("hex"));
    });
  });
}

// DB 조회처럼 "결과를 기다리기만 하는 일"을 흉내 낸다. 기다리는 동안 이벤트 루프는 비어 있다.
export function waitLikeDb(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}
