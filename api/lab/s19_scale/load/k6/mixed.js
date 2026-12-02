// 16단계: 섞인 요청 부하. k6 가 컨테이너 안에서 돌며 프록시(Caddy)를 거쳐 서버 두 대에 보낸다.
//
// 실행(stack.py 가 부른다): docker compose -p books-cache run --rm k6 run -e SCENARIO=steady -e RATE=50 ... /scripts/mixed.js
//
// 요청을 "도착 비율"로 보낸다(arrival-rate). 응답이 늦어져도 정한 비율대로 새 요청을 시작한다. 응답을 받은 뒤 다음 요청을 보내는
// 방식(15단계 traffic.py)은 서버가 느려지면 보내는 쪽도 함께 느려져, 서버가 버거워하는 순간을 가린다.
// 보낼 사용자(VU)가 모자라 시작하지 못한 반복은 dropped_iterations 로 따로 센다(부하 도구 쪽 한계).
//
// 섞는 비율(한 번의 반복 = 아래 일 하나. 대여와 결제는 요청 여러 개)
//   목록 50%, 저자로 찾기 15%, 책 한 권 15%, 내 정보 8%, 빌리고 반납 7%, 빌리고 결제하고 반납 3%, 로그인 2%
//   LOGIN_SHARE=0 이면 로그인 2% 를 목록으로 보낸다
// MIX=read 면 읽기만(목록 60%, 저자 20%, 책 한 권 20%)
//
// 응답을 나눠 센다(outcome_ms 지표의 cls 꼬리표. 값은 걸린 시간):
//   ok(2xx·3xx), client(그 밖의 4xx), r429(요청 수 제한), shed(503 overloaded: 서버가 덜어 냄),
//   app5xx(서버가 만든 5xx. problem 의 type 을 type 꼬리표로), proxy5xx(본문이 problem 이 아닌 5xx: 프록시가 만든 502·503 등),
//   neterr(응답을 받지 못함: 연결 실패, 시간 초과)

import http from 'k6/http';
import { Counter, Trend } from 'k6/metrics';
import exec from 'k6/execution';

const BASE = 'https://localhost';
const PASSWORD = open('/run/secrets/load_password').trim();
const MEMBERS = parseInt(__ENV.MEMBERS || '400');     // setup 에서 로그인해 둘 회원 수. VU 마다 다른 회원을 쓴다(대여 한도 3권)
const BOOKS = parseInt(__ENV.BOOKS || '200000');
const AUTHORS = parseInt(__ENV.AUTHORS || '2000');
const MIX = __ENV.MIX || 'default';
const TIMEOUT = __ENV.TIMEOUT || '10s';               // 클라이언트가 기다리는 최대 시간. 넘으면 neterr
const LOGIN_SHARE = parseFloat(__ENV.LOGIN_SHARE || '0.02');  // 로그인 비율. 0 이면 그 몫을 목록으로 보낸다(병목 가려내기, 실험 3)

const outcome = new Trend('outcome_ms');   // 값은 걸린 시간(ms). analyze.py 가 같은 줄에서 시작 시각을 구한다(19단계 2회차)
const scenarioStart = new Counter('scenario_start');   // setup 이 끝난 시각(본 부하가 시작되는 시각). analyze.py 가 구간의 0초로 쓴다
const arrival = new Counter('arrival');                 // 반복 하나가 시작된 시각(도착). 계단마다 실제로 보낸 반복 수를 센다

function scenario() {
  const s = __ENV.SCENARIO || 'steady';
  const rate = parseInt(__ENV.RATE || '50');
  const vus = parseInt(__ENV.MAX_VUS || '400');
  const base = { timeUnit: '1s', preAllocatedVUs: Math.min(vus, 100), maxVUs: vus, exec: 'mixed' };
  if (s === 'steady') {
    return { executor: 'constant-arrival-rate', rate, duration: __ENV.DURATION || '60s', ...base };
  }
  if (s === 'ramp') {
    // RATE 에서 시작해 STEP 씩 올린다. 계단마다 HOLD 동안 머문다(계단마다 지표를 따로 읽으려고)
    const step = parseInt(__ENV.STEP || '25'), top = parseInt(__ENV.TOP || '400'), hold = __ENV.HOLD || '20s';
    const stages = [];
    for (let r = rate; r <= top; r += step) {
      stages.push({ target: r, duration: '2s' }, { target: r, duration: hold });
    }
    return { executor: 'ramping-arrival-rate', startRate: rate, stages, ...base };
  }
  if (s === 'spike') {
    // 평소 RATE → 갑자기 PEAK(1초 만에) → SPIKE_FOR 동안 유지 → 다시 RATE 로 → AFTER 동안 회복을 본다
    const peak = parseInt(__ENV.PEAK || '300');
    return {
      executor: 'ramping-arrival-rate', startRate: rate, ...base,
      stages: [{ target: rate, duration: __ENV.BEFORE || '20s' }, { target: peak, duration: '1s' },
               { target: peak, duration: __ENV.SPIKE_FOR || '30s' }, { target: rate, duration: '1s' },
               { target: rate, duration: __ENV.AFTER || '40s' }],
    };
  }
  throw new Error(`모르는 SCENARIO: ${s}`);
}

const NAMES = ['list', 'author', 'detail', 'me', 'rent', 'return', 'pay', 'login'];
const thresholds = {};
for (const n of NAMES) thresholds[`http_req_duration{name:${n}}`] = ['max>=0'];  // 이름별 요약을 결과에 넣기 위한 것(합격 기준 아님)

export const options = {
  scenarios: { main: scenario() },
  insecureSkipTLSVerify: true,              // Caddy 가 만든 이 컴퓨터용 인증서(자체 서명). 실습 묶음에만 쓴다
  hosts: { localhost: '172.30.29.10' },     // 인증서의 이름(localhost)으로 프록시 컨테이너에 접속한다
  summaryTrendStats: ['avg', 'min', 'med', 'p(90)', 'p(95)', 'p(99)', 'max'],
  thresholds,
  setupTimeout: '180s',
  noConnectionReuse: false,
  userAgent: 'books-cache-test/16',
};

function classify(res, name) {
  let cls;
  let type = '';
  if (res.status === 0) {
    cls = 'neterr';
  } else if (res.status === 429) {
    cls = 'r429';
  } else if (res.status >= 500) {
    const ct = res.headers['Content-Type'] || '';
    if (ct.indexOf('application/problem+json') >= 0) {
      try { type = (JSON.parse(res.body).type || '').split('/').pop(); } catch (e) { type = 'unparsed'; }
      cls = type === 'overloaded' ? 'shed' : 'app5xx';
    } else {
      cls = 'proxy5xx';
    }
  } else if (res.status >= 400) {
    cls = 'client';
  } else {
    cls = 'ok';
  }
  outcome.add(res.timings.duration, { cls, name, type, status: String(res.status) });
  return cls;
}

function call(method, path, body, token, name, extra) {
  const headers = { 'Content-Type': 'application/json' };
  if (token) headers.Authorization = `Bearer ${token}`;
  Object.assign(headers, extra || {});
  const res = http.request(method, BASE + path, body === null ? null : JSON.stringify(body),
                           { headers, tags: { name }, timeout: TIMEOUT });
  classify(res, name);
  return res;
}

function email(i) { return `load${String(i).padStart(4, '0')}@example.com`; }
function rand(n) { return 1 + Math.floor(Math.random() * n); }

export function setup() {
  // 회원 MEMBERS 명을 10명씩 묶어 로그인한다(로그인은 비밀번호 해시 계산이 있어 느리다). 시간이 결과에 섞이지 않게 setup 에서 한다
  const tokens = [];
  for (let i = 1; i <= MEMBERS; i += 10) {
    const batch = [];
    for (let j = i; j < Math.min(i + 10, MEMBERS + 1); j++) {
      batch.push(['POST', `${BASE}/v2/auth/login`, JSON.stringify({ email: email(j), password: PASSWORD }),
                  { headers: { 'Content-Type': 'application/json' }, tags: { name: 'setup' }, timeout: '30s' }]);
    }
    for (const res of http.batch(batch)) {
      if (res.status !== 200) throw new Error(`setup 로그인 실패: ${res.status}`);
      tokens.push(res.json('access_token'));
    }
  }
  scenarioStart.add(1);
  return { tokens };
}

function rentAndReturn(token, pay) {
  const r = call('POST', '/v2/rentals', { book_id: rand(BOOKS) }, token, 'rent');
  if (r.status !== 201) return;
  const id = r.json('id');
  if (pay) {
    const key = `load-${exec.vu.idInTest}-${exec.scenario.iterationInTest}-${Date.now()}`;
    call('POST', '/v2/payments', { rental_id: id, amount: 1000 }, token, 'pay', { 'Idempotency-Key': key });
  }
  call('PATCH', `/v2/rentals/${id}`, { returned: true }, token, 'return');
}

export function mixed(data) {
  arrival.add(1);
  const token = data.tokens[(exec.vu.idInTest - 1) % data.tokens.length];
  const x = Math.random();
  if (MIX === 'read') {
    if (x < 0.6) call('GET', '/v2/books?page_size=20', null, null, 'list');
    else if (x < 0.8) call('GET', `/v2/books?page_size=20&author=${encodeURIComponent(`저자 ${String(rand(AUTHORS)).padStart(4, '0')}`)}`, null, null, 'author');
    else call('GET', `/v2/books/${rand(BOOKS)}`, null, null, 'detail');
    return;
  }
  if (x < 0.50) call('GET', '/v2/books?page_size=20', null, null, 'list');
  else if (x < 0.65) call('GET', `/v2/books?page_size=20&author=${encodeURIComponent(`저자 ${String(rand(AUTHORS)).padStart(4, '0')}`)}`, null, null, 'author');
  else if (x < 0.80) call('GET', `/v2/books/${rand(BOOKS)}`, null, null, 'detail');
  else if (x < 0.88) call('GET', '/v2/me', null, token, 'me');
  else if (x < 0.95) rentAndReturn(token, false);
  else if (x < 0.98) rentAndReturn(token, true);
  else if (x >= 1 - LOGIN_SHARE) call('POST', '/v2/auth/login', { email: email(rand(MEMBERS)), password: PASSWORD }, null, 'login');
  else call('GET', '/v2/books?page_size=20', null, null, 'list');
}

export function handleSummary(data) {
  const name = __ENV.OUT || 'summary';
  return { [`/out/${name}.summary.json`]: JSON.stringify(data) };
}
