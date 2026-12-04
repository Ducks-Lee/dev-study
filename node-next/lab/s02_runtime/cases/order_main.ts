// 실험 3-2. 메인 모듈에서 setTimeout(0)과 setImmediate 중 무엇이 먼저 실행되는지 출력한다.
import { timeoutOrImmediateFirst } from "../src/order.ts";

console.log(await timeoutOrImmediateFirst());
