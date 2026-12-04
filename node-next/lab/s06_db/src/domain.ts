// 도메인 계층: 대여 규칙과 저장소가 지켜야 할 약속(인터페이스)만 둔다. pg, Drizzle, Prisma를 모른다.

export type Book = { id: number; title: string; stock: number };
export type RentalRow = { id: number; bookId: number; memberId: string; title: string };

export type RentResult =
  | { kind: "rented"; rentalId: number }
  | { kind: "not_found" }
  | { kind: "out_of_stock" };

/**
 * 남은 권수 확인과 차감 방식.
 * - nolock: 트랜잭션 안에서 잠그지 않고 읽은 뒤, 읽은 값에서 1을 뺀 값을 쓴다(뒤의 UPDATE는 행을 잠그지만 읽기는 잠그지 않는다).
 * - for_update: SELECT ... FOR UPDATE로 그 행을 잠그고 읽은 뒤 줄인다(비관적 잠금).
 * - conditional: UPDATE ... SET stock = stock - 1 WHERE id = ? AND stock > 0 한 문장으로 확인과 줄이기를 함께 한다.
 *   이 방식은 canRent를 부르지 않고 같은 규칙(stock > 0)을 SQL 조건으로 적는다. 규칙이 두 곳에 있다는 대가가 있다.
 */
export type RentMode = "nolock" | "for_update" | "conditional";
export const RENT_MODES: readonly RentMode[] = ["nolock", "for_update", "conditional"];

/**
 * 저장소가 지킬 약속. 세 방식(pg, Drizzle, Prisma)이 모두 이것을 구현한다.
 * 비교 실험을 위해 실험용 항목(RentMode, afterRead, N+1을 일부러 만드는 rentalsOneByOne, close)이 섞여 있다.
 * 실제 서비스라면 확인·차감 방식 하나만 남기고, 연결 정리는 앱 시작·종료 쪽에 둔다.
 */
export interface LibraryRepo {
  readonly name: string;
  listBooks(): Promise<Book[]>;
  /**
   * 대여 한 건. 성공하면 rentals에 한 줄을 넣고 남은 권수를 1 줄인다.
   * afterRead는 nolock·for_update에서 남은 권수를 읽은 직후, 쓰기 전에 부른다(경쟁을 드러내는 실험과 시험용).
   */
  rent(bookId: number, memberId: string, mode: RentMode, afterRead?: () => Promise<void>): Promise<RentResult>;
  /** 대여 목록과 책 제목. 대여를 읽은 뒤 책을 한 권씩 따로 읽는다(N+1). */
  rentalsOneByOne(): Promise<RentalRow[]>;
  /** 대여 목록과 책 제목을 한 번에 가져온다. */
  rentalsJoined(): Promise<RentalRow[]>;
  close(): Promise<void>;
}

/** 남은 권수 판단: 도메인 규칙. 읽은 값으로 대여 가능한지 정한다. */
export function canRent(book: { stock: number } | undefined): "ok" | "not_found" | "out_of_stock" {
  if (!book) return "not_found";
  return book.stock > 0 ? "ok" : "out_of_stock";
}

export const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

/** n개가 모두 도착할 때까지 기다리는 장벽. 시험에서 "두 요청이 모두 읽은 뒤에 쓴다"는 순서를 고정할 때 쓴다. */
export function barrier(n: number): () => Promise<void> {
  let arrived = 0;
  let open!: () => void;
  const opened = new Promise<void>((r) => (open = r));
  return () => {
    arrived++;
    if (arrived >= n) open();
    return opened;
  };
}
