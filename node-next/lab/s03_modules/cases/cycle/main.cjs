const member = require("./member.cjs");
const rental = require("./rental.cjs");
console.log(JSON.stringify({
  rentalSawMax: rental.sawMax ?? "undefined",
  rentalSawKeys: rental.sawKeys,
  rentalLaterMax: rental.laterMax() ?? "undefined", // 모두 실행된 뒤 함수 안에서 다시 읽어도
  memberMaxNow: member.MAX,
}));
