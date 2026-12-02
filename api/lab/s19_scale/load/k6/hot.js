// 18단계: 인기 도서 읽기 부하. 책 한 권 읽기(GET /v2/books/{id})만 보낸다. 로그인하지 않는다(공개 주소).
// 19단계: KIND=list 면 책 한 권 대신 "빌릴 수 있는 책 목록"(GET /v2/books?available=true&page_size=20&page=1–50)을 보낸다.
//   남은 책만 골라 쪽 번호로 건너뛰느라 DB 일이 책 한 권 읽기보다 많은 읽기다(19-scale.md 실험 1 에서 고른 이유).
//
// 실행(stack.py 가 부른다): docker compose -p books-cache run --rm k6 run -e SCENARIO=steady -e RATE=300 ... /scripts/hot.js
//
// 어느 책을 읽을지: 앞쪽 책일수록 자주 읽는 Zipf 분포(인기 순위 k 인 책의 확률이 1/k^S 에 비례). 기본 HOT_BOOKS=10000, S=1.0.
//   이 설정이면 1위 책 하나가 요청의 약 10%, 상위 100권이 약 53%, 상위 1000권이 약 77% 를 받는다(아래 setup 이 계산해 로그로 남긴다).
// HOT_BOOKS=1 이면 모든 요청이 책 1 하나로 간다(실험 0: 같은 행을 읽는 요청끼리 잠금을 기다리는지).
// 도착 비율 방식(mixed.js 머리말과 같다). 응답을 나눠 세는 방법도 mixed.js 와 같다(outcome_ms 지표의 cls 꼬리표).

import http from 'k6/http';
import { Counter, Trend } from 'k6/metrics';

const BASE = 'https://localhost';
const HOT_BOOKS = parseInt(__ENV.HOT_BOOKS || '10000');
const S = parseFloat(__ENV.S || '1.0');
const TIMEOUT = __ENV.TIMEOUT || '10s';
const KIND = __ENV.KIND || 'detail';
if (KIND !== 'detail' && KIND !== 'list') throw new Error(`모르는 KIND: ${KIND}`);

const outcome = new Trend('outcome_ms');   // 값은 걸린 시간(ms). analyze.py 가 같은 줄에서 시작 시각을 구한다(19단계 2회차)
const scenarioStart = new Counter('scenario_start');
const arrival = new Counter('arrival');

// 누적 확률표(VU 마다 한 번 만든다. 1만 칸)
const cdf = new Float64Array(HOT_BOOKS);
{
  let sum = 0;
  for (let k = 1; k <= HOT_BOOKS; k++) { sum += 1 / Math.pow(k, S); cdf[k - 1] = sum; }
  for (let i = 0; i < HOT_BOOKS; i++) cdf[i] /= sum;
}

function pick() {
  const x = Math.random();
  let lo = 0, hi = HOT_BOOKS - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (cdf[mid] < x) lo = mid + 1; else hi = mid;
  }
  return lo + 1;
}

function scenario() {
  const s = __ENV.SCENARIO || 'steady';
  const rate = parseInt(__ENV.RATE || '300');
  const vus = parseInt(__ENV.MAX_VUS || '400');
  const base = { timeUnit: '1s', preAllocatedVUs: Math.min(vus, 100), maxVUs: vus, exec: 'hot' };
  if (s === 'steady') {
    return { executor: 'constant-arrival-rate', rate, duration: __ENV.DURATION || '60s', ...base };
  }
  if (s === 'ramp') {
    const step = parseInt(__ENV.STEP || '100'), top = parseInt(__ENV.TOP || '1500'), hold = __ENV.HOLD || '20s';
    // WARMUP 초 동안 WARM_RATE 로 먼저 보낸다(캐시를 데우는 구간. analyze.ramp_steps 의 offset 으로 판정에서 뺀다)
    const warmup = parseInt(__ENV.WARMUP || '0'), warmRate = parseInt(__ENV.WARM_RATE || '100');
    const stages = warmup > 0 ? [{ target: warmRate, duration: `${warmup}s` }] : [];
    for (let r = rate; r <= top; r += step) stages.push({ target: r, duration: '2s' }, { target: r, duration: hold });
    return { executor: 'ramping-arrival-rate', startRate: warmup > 0 ? warmRate : rate, stages, ...base };
  }
  throw new Error(`모르는 SCENARIO: ${s}`);
}

export const options = {
  scenarios: { main: scenario() },
  insecureSkipTLSVerify: true,
  hosts: { localhost: '172.30.29.10' },
  summaryTrendStats: ['avg', 'min', 'med', 'p(90)', 'p(95)', 'p(99)', 'max'],
  thresholds: { [`http_req_duration{name:${KIND}}`]: ['max>=0'] },   // 이름별 요약을 결과에 넣기 위한 것(합격 기준 아님)
  noConnectionReuse: false,
  userAgent: 'books-scale-test/19',
};

function classify(res) {
  let cls;
  let type = '';
  if (res.status === 0) cls = 'neterr';
  else if (res.status === 429) cls = 'r429';
  else if (res.status >= 500) {
    const ct = res.headers['Content-Type'] || '';
    if (ct.indexOf('application/problem+json') >= 0) {
      try { type = (JSON.parse(res.body).type || '').split('/').pop(); } catch (e) { type = 'unparsed'; }
      cls = type === 'overloaded' ? 'shed' : 'app5xx';
    } else cls = 'proxy5xx';
  } else if (res.status >= 400) cls = 'client';
  else cls = 'ok';
  outcome.add(res.timings.duration, { cls, name: KIND, type, status: String(res.status) });
}

export function setup() {
  const top = (n) => (n <= HOT_BOOKS ? cdf[n - 1] : 1);
  console.log(`zipf S=${S} books=${HOT_BOOKS} top1=${top(1).toFixed(3)} top100=${top(100).toFixed(3)} top1000=${top(1000).toFixed(3)}`);
  scenarioStart.add(1);
  return {};
}

export function hot() {
  arrival.add(1);
  const url = KIND === 'list'
    ? `${BASE}/v2/books?available=true&page_size=20&page=${1 + Math.floor(Math.random() * 50)}`
    : `${BASE}/v2/books/${pick()}`;
  const res = http.get(url, { tags: { name: KIND }, timeout: TIMEOUT });
  classify(res);
}

export function handleSummary(data) {
  const name = __ENV.OUT || 'summary';
  return { [`/out/${name}.summary.json`]: JSON.stringify(data) };
}
