// 인프라 계층: 접속 주소, 시험용 DB 만들기, 표 초기화, 실제로 DB에 간 SQL 기록.
import { readFileSync } from "node:fs";
import pg from "pg";

const BASE = process.env.NN_PG_BASE ?? "postgresql://nn:study@127.0.0.1:5590";
export const TEST_DB = "library_test";
export const TEST_URL = `${BASE}/${TEST_DB}`;
const ADMIN_URL = `${BASE}/library`;

/** library_test가 없으면 만든다. 서버용 library DB에는 표를 만들지 않는다. */
export async function ensureTestDb(): Promise<void> {
  const admin = new pg.Client({ connectionString: ADMIN_URL });
  await admin.connect();
  try {
    const r = await admin.query("SELECT 1 FROM pg_database WHERE datname = $1", [TEST_DB]);
    if (r.rowCount === 0) await admin.query(`CREATE DATABASE ${TEST_DB}`);
  } finally {
    await admin.end();
  }
}

const SCHEMA_SQL = readFileSync(new URL("./schema.sql", import.meta.url), "utf8");

/** 표를 지우고 다시 만든 뒤 책을 넣는다. */
export async function resetDb(books: { title: string; stock: number }[]): Promise<void> {
  const c = new pg.Client({ connectionString: TEST_URL });
  await c.connect();
  try {
    await c.query(SCHEMA_SQL);
    for (const b of books) await c.query("INSERT INTO books (title, stock) VALUES ($1, $2)", [b.title, b.stock]);
  } finally {
    await c.end();
  }
}

/** 대여 n건을 바로 넣는다(N+1 실험 준비). 책 m권에 고르게 나눈다. */
export async function seedRentals(n: number, m: number): Promise<void> {
  const c = new pg.Client({ connectionString: TEST_URL });
  await c.connect();
  try {
    await c.query(
      "INSERT INTO rentals (book_id, member_id) SELECT (g % $2) + 1, 'M' || lpad((g % 10000)::text, 4, '0') FROM generate_series(0, $1 - 1) g",
      [n, m],
    );
  } finally {
    await c.end();
  }
}

export type SqlLog = { text: string; conn: number }[];

/**
 * 연결 묶음(pg.Pool)을 만들고, 그 묶음의 연결로 실제로 보낸 SQL을 모두 기록한다.
 * pg, Drizzle, Prisma(@prisma/adapter-pg) 모두 이 묶음을 쓰게 해서, 세 방식이 DB에 보낸 SQL을 같은 자리에서 센다.
 * conn은 연결 번호(묶음 안에서 몇 번째로 열린 연결인가)다.
 */
export function recordingPool(opts: pg.PoolConfig = {}): { pool: pg.Pool; log: SqlLog } {
  const log: SqlLog = [];
  const pool = new pg.Pool({ connectionString: TEST_URL, ...opts });
  let next = 0;
  pool.on("connect", (client) => {
    const id = ++next;
    const orig = client.query.bind(client) as (...a: unknown[]) => unknown;
    (client as unknown as { query: (...a: unknown[]) => unknown }).query = (...args: unknown[]) => {
      const first = args[0] as string | { text?: string; name?: string } | undefined;
      const text = typeof first === "string" ? first : (first?.text ?? "(이름만 있는 준비된 문장)");
      log.push({ text: text.replace(/\s+/g, " ").trim(), conn: id });
      return orig(...args);
    };
  });
  return { pool, log };
}
