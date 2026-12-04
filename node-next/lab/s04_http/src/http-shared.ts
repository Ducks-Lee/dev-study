// 세 서버가 함께 쓰는 표현 계층 도우미: 손으로 하는 최소 입력 검증과 오류 응답 모양.
// 제대로 된 검증(규칙에서 타입 만들기)과 RFC 9457 오류 형식은 5단계(Zod)에서 한다.

export type ErrorBody = { error: string; message: string };

export function errorBody(error: string, message: string): ErrorBody {
  return { error, message };
}

// 주소의 책 번호. "1"은 1, "1abc", "0", "-1", "1.5"는 거절한다.
export function parseBookId(raw: string): number | undefined {
  if (!/^[1-9][0-9]{0,8}$/.test(raw)) return undefined;
  return Number(raw);
}

// 대여 요청 본문 { "bookId": 양의 정수 }. 이미 JSON으로 읽은 값을 받는다.
export function readRentInput(body: unknown): { bookId: number } | ErrorBody {
  if (typeof body !== "object" || body === null || Array.isArray(body)) {
    return errorBody("invalid-body", "본문은 JSON 객체여야 한다");
  }
  const bookId = (body as Record<string, unknown>).bookId;
  if (typeof bookId !== "number" || !Number.isInteger(bookId) || bookId < 1) {
    return errorBody("invalid-book-id", "bookId는 1 이상의 정수여야 한다");
  }
  return { bookId };
}

// 기다리는 일 흉내(DB를 ms만큼 기다림). 처리량 실험 2에서 쓴다.
export function waitLikeDb(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}
