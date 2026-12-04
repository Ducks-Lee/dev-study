// 실험 1. 세 방식이 DB에 실제로 보낸 SQL과, 대여 목록을 읽을 때의 문장 수(N+1)와 시간.
// 출력: 마지막 줄에 JSON 한 줄.
import { performance } from "node:perf_hooks";
import { ensureTestDb, resetDb, seedRentals } from "../src/db.ts";
import { DrizzleRepo } from "../src/repo-drizzle.ts";
import { PrismaRepo } from "../src/repo-prisma.ts";
import { makeRepo, REPO_NAMES } from "../src/repos.ts";

await ensureTestDb();
const books = Array.from({ length: 10 }, (_, i) => ({ title: `책 ${i + 1}`, stock: 5 }));
const median = (xs: number[]) => [...xs].sort((a, b) => a - b)[Math.floor(xs.length / 2)]!;
const out: Record<string, unknown> = {};

for (const name of REPO_NAMES) {
  await resetDb(books);
  await seedRentals(100, 10);
  const { repo, log } = makeRepo(name, { max: 10 });
  const take = async (fn: () => Promise<unknown>) => {
    log.length = 0;
    const v = await fn();
    return { sql: log.map((l) => l.text), count: log.length, rows: Array.isArray(v) ? v.length : undefined };
  };
  const r: Record<string, unknown> = {};
  r.listBooks = await take(() => repo.listBooks());
  r.rentConditional = await take(() => repo.rent(1, "M0001", "conditional"));
  r.rentForUpdate = await take(() => repo.rent(2, "M0001", "for_update"));
  r.rentNoLock = await take(() => repo.rent(3, "M0001", "nolock"));
  r.rentNotFound = await take(() => repo.rent(99, "M0001", "conditional"));
  const one = await take(() => repo.rentalsOneByOne());
  r.oneByOne = { count: one.count, rows: one.rows, first3: one.sql.slice(0, 3) };
  r.joined = await take(() => repo.rentalsJoined());
  if (repo instanceof DrizzleRepo) r.relational = await take(() => repo.rentalsRelational());
  if (repo instanceof PrismaRepo) {
    const all = await take(() => repo.rentalsFindUniqueAll());
    r.findUniqueAll = { count: all.count, rows: all.rows, sql: all.sql };
  }
  await repo.close();

  // 시간: 대여 1,000건(책 100권)에서 하나씩 대 한 번에. 같은 연결 묶음을 다시 만들어 데운 뒤 5번 잰다.
  await resetDb(Array.from({ length: 100 }, (_, i) => ({ title: `책 ${i + 1}`, stock: 5 })));
  await seedRentals(1000, 100);
  const t = makeRepo(name, { max: 10 });
  await t.repo.rentalsOneByOne();
  await t.repo.rentalsJoined();
  const oneMs: number[] = [];
  const joinMs: number[] = [];
  for (let i = 0; i < 5; i++) {
    let s = performance.now();
    await t.repo.rentalsOneByOne();
    oneMs.push(performance.now() - s);
    s = performance.now();
    await t.repo.rentalsJoined();
    joinMs.push(performance.now() - s);
  }
  r.time1000 = { oneByOneMs: +median(oneMs).toFixed(1), joinedMs: +median(joinMs).toFixed(1), oneRuns: oneMs.map((x) => +x.toFixed(1)), joinRuns: joinMs.map((x) => +x.toFixed(1)) };
  await t.repo.close();
  out[name] = r;
}
console.log(JSON.stringify(out));
