// Drizzle 표 정의. 표 구조는 src/schema.sql, prisma/schema.prisma와 같게 맞춘다.
import { relations } from "drizzle-orm";
import { index, integer, pgTable, serial, text, timestamp } from "drizzle-orm/pg-core";

export const books = pgTable("books", {
  id: serial("id").primaryKey(),
  title: text("title").notNull(),
  stock: integer("stock").notNull(),
});

export const rentals = pgTable(
  "rentals",
  {
    id: serial("id").primaryKey(),
    bookId: integer("book_id").notNull().references(() => books.id),
    memberId: text("member_id").notNull(),
    rentedAt: timestamp("rented_at", { withTimezone: true, precision: 6 }).notNull().defaultNow(),
  },
  (t) => [index("rentals_book_id_idx").on(t.bookId)],
);

export const booksRelations = relations(books, ({ many }) => ({ rentals: many(rentals) }));
export const rentalsRelations = relations(rentals, ({ one }) => ({ book: one(books, { fields: [rentals.bookId], references: [books.id] }) }));
