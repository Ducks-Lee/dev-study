// 23단계: 표 구조를 바꾸고 판을 바꾸는 동안 회원 서비스에 일정한 부하를 건다(프록시를 거쳐).
// 요청은 옛 클라이언트 모양(본문에 name 만)으로 보낸다. 판이 바뀌어도 옛 클라이언트가 깨지지 않는지 본다.
// 섞기: 읽기 70%, 만들기 15%, 이름 바꾸기 15%. 결과는 outcome 카운터의 꼬리표(ver=답한 판, status, kind, name=응답에 name 이 있는가)로 남긴다.
import http from "k6/http";
import { Counter } from "k6/metrics";

const BASE = __ENV.BASE || "http://router:8000";
const RATE = parseInt(__ENV.RATE || "100");
const DURATION = __ENV.DURATION || "60s";
const MEMBERS = parseInt(__ENV.MEMBERS || "1000");
const outcome = new Counter("outcome");
const FAMILIES = ["김", "이", "박", "최", "남궁"];
const GIVENS = ["민수", "지은", "서준", "하은"];

export const options = {
  discardResponseBodies: false,
  scenarios: {
    load: { executor: "constant-arrival-rate", rate: RATE, timeUnit: "1s", duration: DURATION,
            preAllocatedVUs: Math.max(20, RATE), maxVUs: Math.max(200, RATE * 4) },
  },
};

function pickName() {
  return FAMILIES[Math.floor(Math.random() * FAMILIES.length)] + " " + GIVENS[Math.floor(Math.random() * GIVENS.length)];
}

export default function () {
  const r = Math.random();
  const id = 1 + Math.floor(Math.random() * MEMBERS);
  let res, kind;
  const params = { headers: { "Content-Type": "application/json" }, timeout: "10s" };
  if (r < 0.7) {
    kind = "read";
    res = http.get(`${BASE}/members/${id}`, params);
  } else if (r < 0.85) {
    kind = "create";
    res = http.post(`${BASE}/members`, JSON.stringify({ name: pickName() }), params);
  } else {
    kind = "update";
    res = http.patch(`${BASE}/members/${id}`, JSON.stringify({ name: pickName() }), params);
  }
  let hasName = "n/a";
  if (res.status >= 200 && res.status < 300) {
    try { hasName = typeof res.json("name") === "string" && res.json("name").length > 0 ? "yes" : "no"; }
    catch (e) { hasName = "bad-json"; }
  }
  outcome.add(1, { ver: res.headers["X-App-Version"] || "none", to: res.headers["X-Routed-To"] || "none", status: String(res.status), kind: kind, name: hasName });
}
