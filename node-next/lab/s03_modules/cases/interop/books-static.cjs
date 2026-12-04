// CommonJS 모듈. 내보내는 이름이 코드에 그대로 보인다(module.exports = { ... } 객체 글자).
function findBook(id) {
  return { id, title: "토지" };
}
const LIMIT = 3;
module.exports = { findBook, LIMIT };
