// member.cjs와 rental.cjs가 서로를 require한다(순환 참조).
const rental = require("./rental.cjs");
const MAX = 3;
module.exports = { MAX, canRent: (count) => count < MAX, rentalSawMax: rental.sawMax };
