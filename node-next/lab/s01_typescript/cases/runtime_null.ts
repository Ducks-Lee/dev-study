// 실험 2-2: strict를 끄고 통과한 코드를 실제로 실행하면 어떻게 되는가.
import { titleOf } from "./null_mistakes.ts";

try {
  console.log(titleOf(99)); // 없는 책 번호
} catch (e) {
  console.log(`${(e as Error).name}: ${(e as Error).message}`);
}
