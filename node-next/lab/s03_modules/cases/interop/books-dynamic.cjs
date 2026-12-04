// CommonJS 모듈. 내보내는 객체를 함수가 실행 중에 만든다. 코드만 읽어서는 이름을 알 수 없다.
function build() {
  const out = {};
  for (const name of ["findBook", "LIMIT"]) out[name] = name === "LIMIT" ? 3 : (id) => ({ id, title: "토지" });
  return out;
}
module.exports = build();
