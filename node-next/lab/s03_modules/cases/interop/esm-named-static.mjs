// ESM에서 CommonJS를 이름으로 가져온다(내보내는 이름이 코드에 보이는 경우).
import { findBook, LIMIT } from "./books-static.cjs";
console.log(JSON.stringify({ ok: true, title: findBook(1).title, LIMIT }));
