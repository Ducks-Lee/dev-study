// rental.mjs와 search.mjs가 같은 catalog.mjs를 가져온다. catalog.mjs는 몇 번 실행되고, books 배열은 몇 개인가?
import "./rental.mjs";
import { seen } from "./search.mjs";
const again = await import("./catalog.mjs"); // 같은 주소로 다시 가져오기
const loadsBeforeFresh = globalThis.catalogLoads;
const fresh = await import("./catalog.mjs?copy=2"); // 주소 뒤에 다른 글자를 붙여 가져오기
console.log(JSON.stringify({
  loadsAfterSameImports: loadsBeforeFresh, // rental, search, 다시 가져오기까지 세 번 가져온 뒤
  searchSeesRentalAdd: seen(), // rental.mjs가 넣은 책이 search.mjs에서 보이는가
  againSeesSameBooks: again.books.length,
  loadsAfterFresh: globalThis.catalogLoads,
  freshCopyBooks: fresh.books.length,
}));
