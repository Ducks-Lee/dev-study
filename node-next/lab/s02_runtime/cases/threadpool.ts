// 실험 4. 비밀번호 해시 8개를 한꺼번에 스레드 묶음에 맡기고, 모두 끝날 때까지 걸린 시간을 잰다.
// 스레드 묶음 크기는 실행할 때 환경 변수 UV_THREADPOOL_SIZE로 준다(실행 중에 바꾸면 듣지 않는다).
import { hashAsync, hashSync } from "../src/work.ts";

const N = 8;
hashSync("warm-up"); // 첫 호출의 준비 비용을 빼기 위해 한 번 먼저 돌린다
await hashAsync("warm-up"); // 스레드 묶음은 처음 일을 맡길 때 만들어지므로, 그 준비 시간도 미리 뺀다
const t0 = performance.now();
hashSync("one");
const oneMs = performance.now() - t0;

const t1 = performance.now();
await Promise.all(Array.from({ length: N }, (_, i) => hashAsync(`pw-${i}`)));
const allMs = performance.now() - t1;

console.log(JSON.stringify({
  poolSize: process.env.UV_THREADPOOL_SIZE ?? "기본값",
  tasks: N,
  oneHashMs: Math.round(oneMs),
  allMs: Math.round(allMs),
}));
