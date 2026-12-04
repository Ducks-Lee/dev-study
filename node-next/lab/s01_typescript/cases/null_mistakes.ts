// 실험 2: null(여기서는 undefined) 실수. strict를 켜고 끄며 tsc가 몇 개를 잡는지 센다.
// 실수 네 개 중 셋은 null과 undefined 실수이고, 하나(실수 2)는 인자 타입을 안 적은 실수다.
// 넷 모두 실행 중에 TypeError나 엉뚱한 값을 낼 수 있다.
import { findBook } from "../src/book.ts";

// 실수 1: 찾지 못했을 때를 처리하지 않고 바로 필드를 읽는다.
export function titleOf(id: number): string {
  const book = findBook(id);
  return book.title;
}

// 실수 2: 함수 인자 타입을 안 적었다. strict가 꺼져 있으면 아무 값이나 들어온다(any).
export function stockLabel(book) {
  return book.stock.toFixed(0) + "권";
}

// 실수 3: 선택 필드를 확인 없이 쓴다.
interface Member {
  name: string;
  phone?: string;
}
export function phoneTail(m: Member): string {
  return m.phone.slice(-4);
}

// 실수 4: null을 넣을 수 없는(string으로 선언한) 변수에 null을 넣는다.
export let lastRented: string = "없음";
export function reset() {
  lastRented = null;
}
