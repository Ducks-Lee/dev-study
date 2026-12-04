// 실험 3-1. 파일 읽기 콜백 안에서 다섯 종류를 예약하고 실행 순서를 출력한다.
import { orderInIoCycle } from "../src/order.ts";

console.log((await orderInIoCycle(import.meta.filename)).join(" → "));
