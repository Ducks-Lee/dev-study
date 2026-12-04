// 인프라 계층(방식 1): pg 드라이버로 SQL을 직접 쓴다.
import type pg from "pg";
import { canRent, type Book, type LibraryRepo, type RentMode, type RentResult, type RentalRow } from "./domain.ts";

export class PgRepo implements LibraryRepo {
  readonly name = "pg";
  private readonly pool: pg.Pool;
  constructor(pool: pg.Pool) {
    this.pool = pool;
  }

  async listBooks(): Promise<Book[]> {
    const r = await this.pool.query<Book>("SELECT id, title, stock FROM books ORDER BY id");
    return r.rows;
  }

  async rent(bookId: number, memberId: string, mode: RentMode, afterRead?: () => Promise<void>): Promise<RentResult> {
    // 트랜잭션은 한 연결 안에서만 이어진다. 그래서 묶음에서 연결 하나를 빌려 BEGIN부터 COMMIT까지 그 연결만 쓴다.
    const client = await this.pool.connect();
    let broken: Error | undefined;
    try {
      await client.query("BEGIN");
      let result: RentResult;
      if (mode === "conditional") {
        const u = await client.query("UPDATE books SET stock = stock - 1 WHERE id = $1 AND stock > 0 RETURNING id", [bookId]);
        if (u.rowCount === 0) {
          const e = await client.query("SELECT 1 FROM books WHERE id = $1", [bookId]);
          result = e.rowCount === 0 ? { kind: "not_found" } : { kind: "out_of_stock" };
        } else {
          result = await this.insertRental(client, bookId, memberId);
        }
      } else {
        const lock = mode === "for_update" ? " FOR UPDATE" : "";
        const r = await client.query<{ stock: number }>(`SELECT stock FROM books WHERE id = $1${lock}`, [bookId]);
        const verdict = canRent(r.rows[0]);
        if (verdict !== "ok") {
          result = { kind: verdict };
        } else {
          if (afterRead) await afterRead();
          // 읽은 값에서 1을 뺀 값을 쓴다. 잠금이 없으면 그사이 다른 요청이 같은 값을 읽었을 수 있다.
          await client.query("UPDATE books SET stock = $2 WHERE id = $1", [bookId, r.rows[0]!.stock - 1]);
          result = await this.insertRental(client, bookId, memberId);
        }
      }
      await client.query("COMMIT");
      return result;
    } catch (e) {
      // ROLLBACK마저 실패하면 이 연결의 상태를 믿을 수 없다. release(오류)로 묶음에 돌려주지 않고 닫는다.
      await client.query("ROLLBACK").catch((re: Error) => (broken = re));
      throw e;
    } finally {
      client.release(broken);
    }
  }

  private async insertRental(client: pg.PoolClient, bookId: number, memberId: string): Promise<RentResult> {
    const ins = await client.query<{ id: number }>("INSERT INTO rentals (book_id, member_id) VALUES ($1, $2) RETURNING id", [bookId, memberId]);
    return { kind: "rented", rentalId: ins.rows[0]!.id };
  }

  async rentalsOneByOne(): Promise<RentalRow[]> {
    const rentals = await this.pool.query<{ id: number; book_id: number; member_id: string }>("SELECT id, book_id, member_id FROM rentals ORDER BY id");
    const out: RentalRow[] = [];
    for (const r of rentals.rows) {
      const b = await this.pool.query<{ title: string }>("SELECT title FROM books WHERE id = $1", [r.book_id]);
      out.push({ id: r.id, bookId: r.book_id, memberId: r.member_id, title: b.rows[0]!.title });
    }
    return out;
  }

  async rentalsJoined(): Promise<RentalRow[]> {
    const r = await this.pool.query<RentalRow>(
      `SELECT r.id, r.book_id AS "bookId", r.member_id AS "memberId", b.title
         FROM rentals r JOIN books b ON b.id = r.book_id ORDER BY r.id`,
    );
    return r.rows;
  }

  async close(): Promise<void> {
    await this.pool.end();
  }
}
