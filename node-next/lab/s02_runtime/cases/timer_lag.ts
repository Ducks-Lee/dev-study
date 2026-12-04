// 실험 1-1. setTimeout(0)으로 예약한 뒤 콜백이 실행될 때까지 흐른 시간을 잰다(Node.js는 0을 1ms로 바꾼다).
// 예약 직후 아무것도 안 할 때와, 200ms 동안 계산(spin)할 때를 비교한다.
import { spin } from "../src/work.ts";

function lateness(busyMs: number): Promise<number> {
  return new Promise((resolve) => {
    const scheduled = performance.now();
    setTimeout(() => resolve(performance.now() - scheduled), 0);
    if (busyMs > 0) spin(busyMs);
  });
}

const idle = await lateness(0);
const busy = await lateness(200);
console.log(JSON.stringify({ idleMs: Math.round(idle * 10) / 10, busyMs: Math.round(busy * 10) / 10 }));
