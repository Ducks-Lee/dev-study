// 콜백이 실행되는 순서를 기록한다.
import { readFile } from "node:fs";

// 파일 읽기 콜백(입출력 처리 중) 안에서 다섯 종류를 예약하고, 실행된 순서를 돌려준다.
// Node.js 문서에 따르면 입출력 콜백 안에서는 setImmediate가 setTimeout(0)보다 항상 먼저다.
export function orderInIoCycle(file: string): Promise<string[]> {
  return new Promise((resolve, reject) => {
    readFile(file, (err) => {
      if (err) return reject(err);
      const seen: string[] = [];
      const done = () => {
        if (seen.length === 5) resolve(seen);
      };
      setTimeout(() => { seen.push("setTimeout"); done(); }, 0);
      setImmediate(() => { seen.push("setImmediate"); done(); });
      Promise.resolve().then(() => { seen.push("promise"); done(); });
      process.nextTick(() => { seen.push("nextTick"); done(); });
      seen.push("sync");
    });
  });
}

// 맨 처음 실행되는 코드(메인 모듈)에서 setTimeout(0)과 setImmediate만 예약하고 어느 쪽이 먼저인지 돌려준다.
// 문서는 이 경우 순서가 정해져 있지 않다고 적는다.
export function timeoutOrImmediateFirst(): Promise<"setTimeout" | "setImmediate"> {
  return new Promise((resolve) => {
    let first: "setTimeout" | "setImmediate" | null = null;
    setTimeout(() => { first ??= "setTimeout"; resolve(first); }, 0);
    setImmediate(() => { first ??= "setImmediate"; resolve(first); });
  });
}
