// 처리량 실험 한 회: autocannon으로 주소 하나에 연결 50개로 5초 동안 요청을 보낸다.
// 쓰는 법: node cases/bench.ts <기준 주소> <경로> [초]
// 결과: 초당 처리한 요청 수(평균)와 응답 시간 중앙값, 99번째 백분위 값(ms), 오류 수.
import autocannon from "autocannon";

const [base, path, secs] = process.argv.slice(2);
const result = await autocannon({ url: `${base}${path}`, connections: 50, duration: Number(secs ?? "5") });
console.log(
  JSON.stringify({
    rps: Math.round(result.requests.average),
    p50: result.latency.p50,
    p99: result.latency.p99,
    errors: result.errors + result.timeouts + result.non2xx,
  }),
);
