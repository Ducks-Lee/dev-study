// 실험 1-3: 구조적 타입의 예외. 객체를 함수 호출 자리에 바로 적으면서
// 타입에 없는 속성을 붙이면 "초과 속성 검사"에 걸린다. 변수에 담았다가 넘기면 통과한다.
import type { Book } from "../src/book.ts";

function rentable(book: Book): boolean {
  return book.stock > 0;
}

const room = { id: 7, title: "스터디룸 A", stock: 3, seats: 6 };
rentable(room); // 통과: 변수로 넘기면 남는 속성(seats)을 따지지 않는다
rentable({ id: 7, title: "스터디룸 A", stock: 3, seats: 6 }); // 오류: 바로 적은 객체의 남는 속성
