// 인프라 계층(방식 2): Drizzle. TypeScript로 쓴 질의가 거의 그대로 SQL 한 문장이 된다.
import { and, asc, eq, gt, sql } from "drizzle-orm";
import { drizzle, type NodePgDatabase } from "drizzle-orm/node-postgres";
import type pg from "pg";
import { canRent, type Book, type LibraryRepo, type RentMode, type RentResult, type RentalRow } from "./domain.ts";
import * as schema from "./drizzle-schema.ts";

type Db = NodePgDatabase<typeof schema>;
type Tx = Parameters<Parameters<Db["transaction"]>[0]>[0];

export class DrizzleRepo implements LibraryRepo {
  readonly name = "drizzle";
  readonly db: Db;
  private readonly pool: pg.Pool;
  constructor(pool: pg.Pool) {
    this.pool = pool;
    this.db = drizzle(pool, { schema });
  }

  async listBooks(): Promise<Book[]> {
    return this.db.select().from(schema.books).orderBy(asc(schema.books.id));
  }

  async rent(bookId: number, memberId: string, mode: RentMode, afterRead?: () => Promise<void>): Promise<RentResult> {
    // db.transaction은 묶음에서 연결 하나를 빌려 BEGIN, 함수, COMMIT(오류면 ROLLBACK)을 그 연결에서 한다.
    // 함수 안에서는 반드시 tx로 질의해야 같은 트랜잭션이다.
    return this.db.transaction(async (tx) => {
      if (mode === "conditional") {
        const u = await tx
          .update(schema.books)
          .set({ stock: sql`${schema.books.stock} - 1` })
          .where(and(eq(schema.books.id, bookId), gt(schema.books.stock, 0)))
          .returning({ id: schema.books.id });
        if (u.length === 0) {
          const e = await tx.select({ id: schema.books.id }).from(schema.books).where(eq(schema.books.id, bookId));
          return e.length === 0 ? { kind: "not_found" } : { kind: "out_of_stock" };
        }
        return this.insertRental(tx, bookId, memberId);
      }
      const q = tx.select({ stock: schema.books.stock }).from(schema.books).where(eq(schema.books.id, bookId));
      const rows = mode === "for_update" ? await q.for("update") : await q;
      const verdict = canRent(rows[0]);
      if (verdict !== "ok") return { kind: verdict };
      if (afterRead) await afterRead();
      await tx.update(schema.books).set({ stock: rows[0]!.stock - 1 }).where(eq(schema.books.id, bookId));
      return this.insertRental(tx, bookId, memberId);
    });
  }

  private async insertRental(tx: Tx, bookId: number, memberId: string): Promise<RentResult> {
    const ins = await tx.insert(schema.rentals).values({ bookId, memberId }).returning({ id: schema.rentals.id });
    return { kind: "rented", rentalId: ins[0]!.id };
  }

  async rentalsOneByOne(): Promise<RentalRow[]> {
    const rs = await this.db.select().from(schema.rentals).orderBy(asc(schema.rentals.id));
    const out: RentalRow[] = [];
    for (const r of rs) {
      const b = await this.db.select({ title: schema.books.title }).from(schema.books).where(eq(schema.books.id, r.bookId));
      out.push({ id: r.id, bookId: r.bookId, memberId: r.memberId, title: b[0]!.title });
    }
    return out;
  }

  async rentalsJoined(): Promise<RentalRow[]> {
    return this.db
      .select({ id: schema.rentals.id, bookId: schema.rentals.bookId, memberId: schema.rentals.memberId, title: schema.books.title })
      .from(schema.rentals)
      .innerJoin(schema.books, eq(schema.books.id, schema.rentals.bookId))
      .orderBy(asc(schema.rentals.id));
  }

  /** Drizzle의 관계 질의(db.query...findMany with). 몇 문장이 나가는지 실험 1에서 본다. */
  async rentalsRelational(): Promise<RentalRow[]> {
    const rs = await this.db.query.rentals.findMany({ with: { book: { columns: { title: true } } }, orderBy: (r, { asc }) => [asc(r.id)] });
    return rs.map((r) => ({ id: r.id, bookId: r.bookId, memberId: r.memberId, title: r.book.title }));
  }

  async close(): Promise<void> {
    await this.pool.end();
  }
}
