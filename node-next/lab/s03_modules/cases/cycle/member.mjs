// ESM 순환 참조. rental.mjs가 member.mjs보다 먼저 실행된다.
import { describeLimit } from "./rental.mjs";
export const MAX = 3;
export function limitText() {
  return `최대 ${MAX}권`;
}
export const summary = describeLimit();
