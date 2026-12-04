// 실험 4-2: src/rental.ts의 대여 결과에 새 종류(연체 중이라 대여 불가)를 하나 더했는데,
// 메시지 함수는 고치지 않은 경우. 나머지는 src/rental.ts와 똑같다.
type RentalResult =
  | { kind: "ok"; rentalId: number; dueDate: string }
  | { kind: "out_of_stock"; bookId: number }
  | { kind: "limit_exceeded"; current: number; max: number }
  | { kind: "overdue"; days: number }; // 새로 더함

export function message(r: RentalResult): string {
  switch (r.kind) {
    case "ok":
      return `대여 번호 ${r.rentalId}, 반납 기한 ${r.dueDate}`;
    case "out_of_stock":
      return `${r.bookId}번 책은 남은 권수가 없다`;
    case "limit_exceeded":
      return `이미 ${r.current}권 빌렸다(최대 ${r.max}권)`;
    default: {
      const unreachable: never = r; // overdue가 남아서 여기서 오류
      return unreachable;
    }
  }
}
