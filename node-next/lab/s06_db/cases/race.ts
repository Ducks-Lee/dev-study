// 실험 2. 남은 1권에 동시 대여 요청 2개를 20번 보낸다. 세 방식 × 세 묶는 법.
// 매 회차 전에 남은 권수를 1로 되돌리고 대여 기록을 지운다. 격리 수준은 지정하지 않는다(PostgreSQL 기본값 READ COMMITTED).
// 두 요청의 읽기 순서는 고정하지 않는다. 그래서 "몇 번 넘겼나"는 관측값이다(순서를 고정한 확인은 test/repos.test.ts).
// 출력: 마지막 줄에 JSON 한 줄.
import pg from "pg";
import { ensureTestDb, resetDb, TEST_URL } from "../src/db.ts";
import { RENT_MODES, sleep, type RentMode, type RentResult } from "../src/domain.ts";
import { makeRepo, REPO_NAMES } from "../src/repos.ts";

const ROUNDS = Number(process.env.S06_ROUNDS ?? 20);
await ensureTestDb();
await resetDb([{ title: "인기 신간", stock: 1 }, { title: "넉넉한 책", stock: 3 }]);
const admin = new pg.Client({ connectionString: TEST_URL });
await admin.connect();

type Tally = { rounds: number; twoRented: number; rented: number; outOfStock: number; errors: string[]; finalStock: Record<string, number>; rentalsPerRound: Record<string, number> };

async function run(name: (typeof REPO_NAMES)[number], mode: RentMode, pauseMs: number, concurrency: number, startStock: number): Promise<Tally> {
  const { repo } = makeRepo(name, { max: 10 });
  const t: Tally = { rounds: ROUNDS, twoRented: 0, rented: 0, outOfStock: 0, errors: [], finalStock: {}, rentalsPerRound: {} };
  // 연결을 미리 열어 둔다(첫 회차만 연결 여는 시간이 끼지 않게).
  await Promise.all(Array.from({ length: concurrency }, () => repo.listBooks()));
  for (let i = 0; i < ROUNDS; i++) {
    await admin.query("DELETE FROM rentals");
    await admin.query("UPDATE books SET stock = $1 WHERE id = 1", [startStock]);
    const rs = await Promise.allSettled(Array.from({ length: concurrency }, (_, k) => repo.rent(1, `M${String(k).padStart(4, "0")}`, mode, pauseMs > 0 ? () => sleep(pauseMs) : undefined)));
    let rentedThisRound = 0;
    for (const r of rs) {
      if (r.status === "rejected") t.errors.push(String((r.reason as Error).message).slice(0, 120));
      else if ((r.value as RentResult).kind === "rented") rentedThisRound++;
      else if ((r.value as RentResult).kind === "out_of_stock") t.outOfStock++;
    }
    t.rented += rentedThisRound;
    if (rentedThisRound > startStock) t.twoRented++;
    const s = (await admin.query("SELECT stock FROM books WHERE id = 1")).rows[0].stock as number;
    const n = Number((await admin.query("SELECT count(*) FROM rentals")).rows[0].count);
    t.finalStock[s] = (t.finalStock[s] ?? 0) + 1;
    t.rentalsPerRound[n] = (t.rentalsPerRound[n] ?? 0) + 1;
  }
  await repo.close();
  return t;
}

const out: Record<string, Record<string, Tally>> = {};
for (const name of REPO_NAMES) {
  out[name] = {};
  for (const mode of RENT_MODES) out[name][`${mode}/pause5`] = await run(name, mode, 5, 2, 1);
  out[name]["nolock/pause0"] = await run(name, "nolock", 0, 2, 1);
  // 남은 3권에 동시 요청 10개: 잠그는 두 방식은 정확히 3건만 성공해야 한다.
  for (const mode of ["for_update", "conditional"] as const) out[name][`${mode}/10req-stock3`] = await run(name, mode, 5, 10, 3);
  out[name]["nolock/10req-stock3"] = await run(name, "nolock", 5, 10, 3);
}
await admin.end();
console.log(JSON.stringify(out));
