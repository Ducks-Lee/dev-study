// 실험 1: 구조적 타입. 이름이 아니라 모양이 맞으면 같은 타입으로 본다.
import type { Book } from "./book.ts";

function rentable(book: Book): boolean {
  return book.stock > 0;
}

// Book이라고 선언한 적이 없는 타입이다. 모양(id, title, stock)만 같다.
interface Magazine {
  id: number;
  title: string;
  stock: number;
}
const magazine: Magazine = { id: 9, title: "월간 개발", stock: 1 };

// 스터디룸(stock은 남은 자리 수)도 우연히 같은 모양이면 통과한다. 이것이 구조적 타입의 함정이다.
const studyRoom = { id: 7, title: "스터디룸 A", stock: 3 };

export const results = {
  magazine: rentable(magazine), // Java라면 컴파일 오류
  studyRoom: rentable(studyRoom), // 뜻이 다른 값인데도 통과
};

// 이름으로 구분하고 싶을 때는 브랜드(표식)를 붙인다. cases/brand_mistake.ts를 본다.
