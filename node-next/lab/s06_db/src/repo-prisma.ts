// 인프라 계층(방식 3): Prisma 7. 스키마 파일에서 만든 클라이언트를 쓰고, DB 접속은 @prisma/adapter-pg가 pg 연결 묶음으로 한다.
import { PrismaPg } from "@prisma/adapter-pg";
import type pg from "pg";
import { PrismaClient } from "../generated/prisma/client.ts";
import { canRent, type Book, type LibraryRepo, type RentMode, type RentResult, type RentalRow } from "./domain.ts";

type Tx = Parameters<Parameters<PrismaClient["$transaction"]>[0]>[0];

export class PrismaRepo implements LibraryRepo {
  readonly name = "prisma";
  readonly prisma: PrismaClient;
  private readonly pool: pg.Pool;
  constructor(pool: pg.Pool, opts: { maxWait?: number; timeout?: number } = {}) {
    this.pool = pool;
    this.prisma = new PrismaClient({
      adapter: new PrismaPg(pool),
      transactionOptions: { maxWait: opts.maxWait ?? 2000, timeout: opts.timeout ?? 5000 },
    });
  }

  async listBooks(): Promise<Book[]> {
    return this.prisma.book.findMany({ orderBy: { id: "asc" } });
  }

  async rent(bookId: number, memberId: string, mode: RentMode, afterRead?: () => Promise<void>): Promise<RentResult> {
    // 대화형 트랜잭션: 함수 안에서는 반드시 tx로 질의해야 같은 트랜잭션(같은 연결)이다.
    return this.prisma.$transaction(async (tx) => {
      if (mode === "conditional") {
        const u = await tx.book.updateMany({ where: { id: bookId, stock: { gt: 0 } }, data: { stock: { decrement: 1 } } });
        if (u.count === 0) {
          const e = await tx.book.findUnique({ where: { id: bookId }, select: { id: true } });
          return e ? { kind: "out_of_stock" } : { kind: "not_found" };
        }
        return this.insertRental(tx, bookId, memberId);
      }
      // Prisma의 질의 함수에는 FOR UPDATE가 없다. 잠그려면 SQL을 직접 쓴다($queryRaw). 값은 자리표시자로 넘어간다.
      const rows =
        mode === "for_update"
          ? await tx.$queryRaw<{ stock: number }[]>`SELECT stock FROM books WHERE id = ${bookId} FOR UPDATE`
          : await tx.book.findMany({ where: { id: bookId }, select: { stock: true } });
      const verdict = canRent(rows[0]);
      if (verdict !== "ok") return { kind: verdict };
      if (afterRead) await afterRead();
      await tx.book.update({ where: { id: bookId }, data: { stock: rows[0]!.stock - 1 } });
      return this.insertRental(tx, bookId, memberId);
    });
  }

  private async insertRental(tx: Tx, bookId: number, memberId: string): Promise<RentResult> {
    const r = await tx.rental.create({ data: { bookId, memberId }, select: { id: true } });
    return { kind: "rented", rentalId: r.id };
  }

  async rentalsOneByOne(): Promise<RentalRow[]> {
    const rs = await this.prisma.rental.findMany({ orderBy: { id: "asc" } });
    const out: RentalRow[] = [];
    for (const r of rs) {
      const b = await this.prisma.book.findUnique({ where: { id: r.bookId }, select: { title: true } });
      out.push({ id: r.id, bookId: r.bookId, memberId: r.memberId, title: b!.title });
    }
    return out;
  }

  /** 같은 N+1 코드를 await 하나씩 대신 Promise.all로 한꺼번에 부른다. Prisma가 findUnique를 묶어 보내는지 본다. */
  async rentalsFindUniqueAll(): Promise<RentalRow[]> {
    const rs = await this.prisma.rental.findMany({ orderBy: { id: "asc" } });
    const titles = await Promise.all(rs.map((r) => this.prisma.book.findUnique({ where: { id: r.bookId }, select: { title: true } })));
    return rs.map((r, i) => ({ id: r.id, bookId: r.bookId, memberId: r.memberId, title: titles[i]!.title }));
  }

  async rentalsJoined(): Promise<RentalRow[]> {
    const rs = await this.prisma.rental.findMany({ orderBy: { id: "asc" }, include: { book: { select: { title: true } } } });
    return rs.map((r) => ({ id: r.id, bookId: r.bookId, memberId: r.memberId, title: r.book.title }));
  }

  async close(): Promise<void> {
    await this.prisma.$disconnect();
    await this.pool.end();
  }
}
