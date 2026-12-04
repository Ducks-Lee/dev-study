// 실험 3. 연결 묶음(pg.Pool) 크기와 기다림, 시간 제한, 트랜잭션 안에서 다른 연결을 쓰는 실수.
// 세 방식 모두 같은 pg.Pool 위에서 돌므로(Prisma도 @prisma/adapter-pg로 pg.Pool을 쓴다), 3-1과 3-2는 pg로만 잰다.
// 출력: 마지막 줄에 JSON 한 줄.
import { performance } from "node:perf_hooks";
import pg from "pg";
import { ensureTestDb, recordingPool, resetDb, TEST_URL } from "../src/db.ts";
import { DrizzleRepo } from "../src/repo-drizzle.ts";
import { PrismaRepo } from "../src/repo-prisma.ts";
import * as schema from "../src/drizzle-schema.ts";
import { eq, sql } from "drizzle-orm";

await ensureTestDb();
const median = (xs: number[]) => [...xs].sort((a, b) => a - b)[Math.floor(xs.length / 2)]!;
const r1 = (x: number) => +x.toFixed(1);
const out: Record<string, unknown> = {};

// 3-1. 요청 20개가 동시에 들어오고, 요청마다 연결 하나로 50ms 걸리는 SQL(pg_sleep)을 한 번 보낸다.
async function burst(max: number, n: number, holdMs: number) {
  const pool = new pg.Pool({ connectionString: TEST_URL, max });
  await Promise.all(Array.from({ length: max }, () => pool.query("SELECT 1"))); // 연결을 미리 연다
  let peakWaiting = 0;
  const t0 = performance.now();
  const waits = await Promise.all(
    Array.from({ length: n }, async () => {
      const s = performance.now();
      const c = await pool.connect();
      const waited = performance.now() - s;
      peakWaiting = Math.max(peakWaiting, pool.waitingCount);
      try {
        await c.query("SELECT pg_sleep($1)", [holdMs / 1000]);
      } finally {
        c.release();
      }
      return waited;
    }),
  );
  const total = performance.now() - t0;
  await pool.end();
  return { total, waitMedian: median(waits), waitMax: Math.max(...waits), peakWaiting };
}
const sizes = [1, 2, 5, 10, 20];
const burstOut: Record<string, unknown> = {};
for (const max of sizes) {
  const runs = [];
  for (let i = 0; i < 3; i++) runs.push(await burst(max, 20, 50));
  burstOut[max] = {
    totalMs: r1(median(runs.map((r) => r.total))),
    waitMedianMs: r1(median(runs.map((r) => r.waitMedian))),
    waitMaxMs: r1(median(runs.map((r) => r.waitMax))),
    peakWaiting: Math.max(...runs.map((r) => r.peakWaiting)),
    totalRuns: runs.map((r) => r1(r.total)),
  };
}
out.burst = burstOut;

// 3-2. 연결을 기다리는 시간에 상한을 둔다(connectionTimeoutMillis). 연결 2개, 요청 20개, 요청마다 200ms.
{
  const pool = new pg.Pool({ connectionString: TEST_URL, max: 2, connectionTimeoutMillis: 300 });
  await Promise.all([pool.query("SELECT 1"), pool.query("SELECT 1")]);
  const t0 = performance.now();
  const rs = await Promise.allSettled(
    Array.from({ length: 20 }, async () => {
      const c = await pool.connect();
      try {
        await c.query("SELECT pg_sleep(0.2)");
      } finally {
        c.release();
      }
    }),
  );
  const failed = rs.filter((r) => r.status === "rejected") as PromiseRejectedResult[];
  out.timeout = { ok: rs.length - failed.length, failed: failed.length, message: failed[0] ? String(failed[0].reason.message) : null, totalMs: r1(performance.now() - t0) };
  await pool.end();
}

// 3-3. 실수: 트랜잭션 안에서 대여 기록을 "묶음(pool)"으로 넣는다. 같은 트랜잭션이 아니다.
async function countState() {
  const c = new pg.Client({ connectionString: TEST_URL });
  await c.connect();
  try {
    const stock = (await c.query("SELECT stock FROM books WHERE id = 1")).rows[0].stock as number;
    const rentals = Number((await c.query("SELECT count(*) FROM rentals")).rows[0].count);
    return { stock, rentals };
  } finally {
    await c.end();
  }
}
const mistakes: Record<string, unknown> = {};
async function attempt(label: string, max: number, fn: (pool: pg.Pool) => Promise<void>, poolOpts: pg.PoolConfig = {}) {
  await resetDb([{ title: "인기 신간", stock: 1 }]);
  const { pool, log } = recordingPool({ max, ...poolOpts });
  const t0 = performance.now();
  let error: string | null = null;
  try {
    await fn(pool);
  } catch (e) {
    const err = e as Error & { cause?: Error };
    // Drizzle은 원래 오류를 cause에 담고, 자기 메시지에는 실패한 SQL을 적는다. 첫 줄과 원인을 함께 남긴다.
    error = String(err.message).split("\n")[0]!.slice(0, 100) + (err.cause ? ` / 원인: ${String(err.cause.message).slice(0, 80)}` : "");
  }
  const ms = r1(performance.now() - t0);
  await new Promise((r) => setTimeout(r, 300)); // 늦게 끝나는 질의가 있으면 마저 끝나게 기다린다
  const after = await countState();
  const conns = [...new Set(log.map((l) => l.conn))].length;
  try {
    await pool.end();
  } catch {}
  mistakes[label] = { max, ms, error, after, connectionsUsed: conns, sql: log.map((l) => `#${l.conn} ${l.text.slice(0, 70)}`) };
}
const boom = () => {
  throw new Error("대여 뒤 처리에서 오류(일부러 냄)");
};

// pg: 빌린 연결(client)로 BEGIN, 남은 권수 줄이기. 대여 기록은 pool.query로(다른 연결). 그 뒤 오류 → ROLLBACK.
const pgMistake = (pool: pg.Pool) => async () => {
  const client = await pool.connect();
  try {
    await client.query("BEGIN");
    await client.query("UPDATE books SET stock = stock - 1 WHERE id = 1 AND stock > 0");
    await pool.query("INSERT INTO rentals (book_id, member_id) VALUES (1, 'M0001')"); // 실수: client가 아니라 pool
    boom();
    await client.query("COMMIT");
  } catch (e) {
    await client.query("ROLLBACK");
    throw e;
  } finally {
    client.release();
  }
};
await attempt("pg/max10", 10, (p) => pgMistake(p)());
await attempt("pg/max1", 1, (p) => pgMistake(p)(), { connectionTimeoutMillis: 2000 });

const drizzleMistake = async (pool: pg.Pool) => {
  const repo = new DrizzleRepo(pool);
  await repo.db.transaction(async (tx) => {
    await tx.update(schema.books).set({ stock: sql`${schema.books.stock} - 1` }).where(eq(schema.books.id, 1));
    await repo.db.insert(schema.rentals).values({ bookId: 1, memberId: "M0001" }); // 실수: tx가 아니라 db
    boom();
  });
};
await attempt("drizzle/max10", 10, drizzleMistake);
await attempt("drizzle/max1", 1, drizzleMistake, { connectionTimeoutMillis: 2000 });

const prismaMistake = (maxWait: number, timeout: number) => async (pool: pg.Pool) => {
  const repo = new PrismaRepo(pool, { maxWait, timeout });
  try {
    await repo.prisma.$transaction(async (tx) => {
      await tx.book.updateMany({ where: { id: 1, stock: { gt: 0 } }, data: { stock: { decrement: 1 } } });
      await repo.prisma.rental.create({ data: { bookId: 1, memberId: "M0001" } }); // 실수: tx가 아니라 prisma
      boom();
    });
  } finally {
    await repo.prisma.$disconnect();
  }
};
await attempt("prisma/max10", 10, prismaMistake(2000, 5000));
await attempt("prisma/max1", 1, prismaMistake(2000, 3000), { connectionTimeoutMillis: 2000 });
// 시간 제한 없는 연결 묶음(pg 기본값 connectionTimeoutMillis 0)에서 연결 하나로 같은 실수를 하면, 무엇이 끝을 내는가.
await attempt("prisma/max1-noPoolTimeout", 1, prismaMistake(2000, 3000));
out.mistakes = mistakes;

console.log(JSON.stringify(out));
