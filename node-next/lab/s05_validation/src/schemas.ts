// 밖에서 들어오는 값의 모양(표현 계층). 스키마 하나에서 실행 중 검사와 TypeScript 타입을 함께 얻는다.
import { z } from "zod";

// 책 번호의 범위. 주소(/books/:id)와 본문(bookId)이 같은 범위를 받게 한 곳에서 정한다.
export const BOOK_ID_MAX = 999_999_999;

// 대여 요청 본문. z.object는 기본으로 모르는 칸을 지운다(strip). 여기서는 모르는 칸이 오면 거절하도록 strictObject를 쓴다.
export const RentBody = z.strictObject({
  bookId: z.int().min(1).max(BOOK_ID_MAX),
  memberId: z.string().regex(/^M[0-9]{4}$/),
  days: z.int().min(1).max(30).default(14),
});
// 검증을 통과한 뒤의 타입(output). days는 기본값이 채워지므로 꼭 있다.
export type RentBody = z.infer<typeof RentBody>;
// 보내는 쪽이 지켜야 하는 타입(input). days는 빠져도 된다.
export type RentBodyInput = z.input<typeof RentBody>;

// 주소의 책 번호. 주소 값은 늘 글자로 오므로 글자를 숫자로 바꿔야 한다.
// z.coerce.number()는 "1e3"(1000), "0x10"(16), " 3 "(3)도 숫자로 바꾼다(실험 3). 그래서 글자 모양을 먼저 정규식으로 좁힌다.
// 정규식 [1-9][0-9]{0,8}은 1부터 999,999,999까지, 곧 BOOK_ID_MAX까지다.
export const BookIdParam = z.string().regex(/^[1-9][0-9]{0,8}$/).transform(Number);

// 쿼리를 받지 않는 주소에 쓴다. 모르는 쿼리가 오면 거절한다.
export const NoQuery = z.strictObject({});

// 목록 주소의 쿼리. 이것도 글자로 온다.
const positiveIntText = z.string().regex(/^[1-9][0-9]{0,8}$/).transform(Number);
export const ListQuery = z.strictObject({
  page: positiveIntText.default(1),
  size: positiveIntText.pipe(z.int().max(100)).default(20),
  available: z.enum(["true", "false"]).transform((v) => v === "true").optional(),
});
export type ListQuery = z.infer<typeof ListQuery>;
