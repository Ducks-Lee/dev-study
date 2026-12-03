// 20단계 부하: 게이트웨이로 책 목록(GET /api/books)과 연체료 결제(POST /api/rentals/{id}/payment)를 정해진 비율로 보낸다.
// 요청마다 걸린 시간을 사용자 지표 rq 에 남긴다(태그: kind = books|pay, status = HTTP 상태, 0 은 k6 시간 제한이나 연결 실패,
// err = k6 오류 번호. 1050 은 요청 시간 제한, 1000번대 그 밖은 연결 실패 등. 오류가 없으면 빈 문자열).
// 끝난 시각(JSON 의 time) - 걸린 시간 = 시작 시각. 장애 구간 나누기는 experiment.py 가 시작 시각으로 한다.
//
// 환경 변수: BOOKS_RATE, PAY_RATE(초당), DURATION(예: 60s), RENTAL_START(이 실행이 쓸 첫 대여 번호), MEMBERS(시드의 회원 수),
//           TOKENS_FILE(회원별 토큰 JSON. experiment.py 가 out 폴더에 만든다), RUN(키 이름에 붙일 실행 이름)
import http from 'k6/http';
import exec from 'k6/execution';
import { Trend } from 'k6/metrics';

const rq = new Trend('rq', true);
const tokens = JSON.parse(open(__ENV.TOKENS_FILE));
const BASE = 'http://gateway/api';
const MEMBERS = Number(__ENV.MEMBERS);
const START = Number(__ENV.RENTAL_START);
const params = { timeout: '10s' };

function scenario(rate, fn) {
  return {
    executor: 'constant-arrival-rate', exec: fn, rate: Number(rate), timeUnit: '1s', duration: __ENV.DURATION,
    preAllocatedVUs: 50, maxVUs: 400,
  };
}

const scenarios = {};
if (Number(__ENV.BOOKS_RATE) > 0) scenarios.books = scenario(__ENV.BOOKS_RATE, 'books');
if (Number(__ENV.PAY_RATE) > 0) scenarios.pay = scenario(__ENV.PAY_RATE, 'pay');

export const options = { scenarios, discardResponseBodies: true, summaryTrendStats: ['p(50)', 'p(99)', 'max'] };

function timed(kind, f) {
  const t0 = Date.now();
  const res = f();
  rq.add(Date.now() - t0, { kind, status: String(res.status), err: res.error_code ? String(res.error_code) : '' });
}

export function books() {
  timed('books', () => http.get(`${BASE}/books?limit=20`, params));
}

export function pay() {
  const rental = START + exec.scenario.iterationInTest;
  const member = 1 + ((rental - 1) % MEMBERS);
  timed('pay', () => http.post(`${BASE}/rentals/${rental}/payment`, null, Object.assign({}, params, {
    headers: { Authorization: `Bearer ${tokens[member]}`, 'Idempotency-Key': `${__ENV.RUN}-${rental}` },
  })));
}
