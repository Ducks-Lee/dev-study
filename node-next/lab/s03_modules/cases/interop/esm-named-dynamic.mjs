// ESM에서 CommonJS를 이름으로 가져온다(내보내는 객체를 실행 중에 만드는 경우).
import { findBook } from "./books-dynamic.cjs";
console.log(JSON.stringify({ ok: true, title: findBook(1).title }));
