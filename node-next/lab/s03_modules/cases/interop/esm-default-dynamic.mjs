// 같은 모듈을 기본값(default)으로 통째로 가져오면 된다.
import books from "./books-dynamic.cjs";
console.log(JSON.stringify({ ok: true, title: books.findBook(1).title, LIMIT: books.LIMIT }));
