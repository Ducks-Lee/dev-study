// 실험 3-1: 밖에서 들어온 JSON이 Book 타입과 다를 때 실제로 무슨 일이 생기는가.
import { parseBook, stockAfterReturn } from "../src/erase.ts";

const fromOutside = '{"id": 1, "title": "객체지향의 사실과 오해", "stock": "2"}'; // stock이 글자
const book = parseBook(fromOutside);
console.log(
  JSON.stringify({
    typeofStock: typeof book.stock,
    stockAfterReturn: stockAfterReturn(book), // 기대: 3
  }),
);
