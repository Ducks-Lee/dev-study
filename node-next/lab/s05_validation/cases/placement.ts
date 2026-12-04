// 실험 4. 업무 규칙(남은 권수 0이면 대여 불가)을 스키마에 둔 나쁜 예와 도메인에 둔 바른 예.
import Fastify from "fastify";

import { Library, type RentResult } from "../src/library.ts";
import { TrustingLibrary, importRentals, mixedRentBody } from "../src/mixed.ts";
import { validationProblem } from "../src/problem.ts";

const ROUNDS = 20;
const WAIT_MS = 5; // DB를 읽고 쓰는 데 걸리는 시간 흉내
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

// 4-1. 남은 1권에 대여 요청 2개가 동시에 온다. 20번 되풀이한다.
// 두 설계 모두 "읽기 5ms, 쓰기 5ms"를 기다린다. 다른 것은 규칙을 확인하는 곳뿐이다.
// 나쁜 예: 읽기(스키마 안) → 기다림 → 쓰기(확인 없음). 바른 예: 기다림 두 번 → rent(확인과 줄이기를 한 번에).
let mixedBothPassed = 0;
let mixedNegative = 0;
for (let i = 0; i < ROUNDS; i++) {
  const lib = new TrustingLibrary([{ id: 3, title: "HTTP 완벽 가이드", stock: 1 }]);
  const schema = mixedRentBody(lib, WAIT_MS);
  const one = async () => {
    const r = await schema.safeParseAsync({ bookId: 3, memberId: "M0001" });
    if (r.success) await lib.rent(r.data, WAIT_MS);
    return r.success;
  };
  const [a, b] = await Promise.all([one(), one()]);
  if (a && b) mixedBothPassed++;
  if ((lib.books[0]?.stock ?? 0) < 0) mixedNegative++;
}
let goodOneEach = 0;
let goodStockZero = 0;
for (let i = 0; i < ROUNDS; i++) {
  const lib = new Library([{ id: 3, title: "HTTP 완벽 가이드", stock: 1 }]);
  const one = async (): Promise<RentResult["kind"]> => {
    await wait(WAIT_MS);
    await wait(WAIT_MS);
    return lib.rent({ bookId: 3, memberId: "M0001", days: 14 }).kind;
  };
  const kinds = await Promise.all([one(), one()]);
  if ([...kinds].sort().join(",") === "out_of_stock,rented") goodOneEach++;
  if (lib.find(3)?.stock === 0) goodStockZero++;
}

// 4-2. 스키마를 지나지 않는 두 번째 입구(일괄 등록 작업).
const batchLib = new TrustingLibrary([{ id: 2, title: "데이터 중심 애플리케이션 설계", stock: 0 }]);
await importRentals(batchLib, [{ bookId: 2, memberId: "M0001", days: 14 }, { bookId: 2, memberId: "M0002", days: 14 }]);
const goodBatch = new Library([{ id: 2, title: "데이터 중심 애플리케이션 설계", stock: 0 }]);
const goodBatchKinds = [1, 2].map((n) => goodBatch.rent({ bookId: 2, memberId: `M000${n}`, days: 14 }).kind);

// 4-3. 남은 권수 0인 책을 HTTP로 빌리려 한다. 나쁜 예의 스키마를 실제 처리 함수에 연결해 상태 코드를 잰다.
const zeroLib = new TrustingLibrary([{ id: 2, title: "데이터 중심 애플리케이션 설계", stock: 0 }]);
const mixedApp = Fastify();
mixedApp.post("/rentals", async (req, reply) => {
  const r = await mixedRentBody(zeroLib, 0).safeParseAsync(req.body, { reportInput: true });
  if (!r.success) {
    const p = validationProblem([{ where: "body", issues: r.error.issues }]);
    return reply.code(p.status).type("application/problem+json").send(p);
  }
  await zeroLib.rent(r.data, 0);
  return reply.code(201).send(r.data);
});
const zeroRes = await mixedApp.inject({ method: "POST", url: "/rentals", payload: { bookId: 2, memberId: "M0001" } });

// 4-4. 비동기 refine이 든 스키마를 safeParse(동기)로 부른다. refine까지 가는 값과, 앞의 타입 오류로 refine이 건너뛰어지는 값.
const syncCall = (value: unknown) => {
  try {
    const r = mixedRentBody(zeroLib, 0).safeParse(value);
    return r.success ? "통과" : `실패 결과(오류 ${r.error.issues.length}개)`;
  } catch (e) {
    return `${(e as Error).constructor.name}: ${(e as Error).message}`;
  }
};

console.log(JSON.stringify({
  rounds: ROUNDS,
  mixed: { bothPassed: mixedBothPassed, negativeStock: mixedNegative },
  good: { oneRentedOneOutOfStock: goodOneEach, stockZero: goodStockZero },
  batch: { mixedStockAfter: batchLib.books[0]?.stock, goodKinds: goodBatchKinds, goodStockAfter: goodBatch.find(2)?.stock },
  zeroStockHttp: { status: zeroRes.statusCode, type: zeroRes.json().type, errors: zeroRes.json().errors },
  syncCall: { reachesRefine: syncCall({ bookId: 2, memberId: "M0001" }), typeErrorFirst: syncCall({ bookId: "x", memberId: "M0001" }) },
}));
