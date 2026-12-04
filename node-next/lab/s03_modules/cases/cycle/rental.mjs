import { MAX, limitText } from "./member.mjs";
// 맨 위에서 MAX를 바로 읽으면? (member.mjs의 const MAX가 아직 실행되지 않았다)
let topLevel;
try {
  topLevel = String(MAX);
} catch (e) {
  topLevel = `${e.name}: ${e.message}`;
}
export const seenAtTop = topLevel;
// 함수 안에서 나중에 읽으면 그때는 값이 있다. limitText는 함수 선언이라 미리 쓸 수 있다.
export function describeLimit() {
  return limitText();
}
