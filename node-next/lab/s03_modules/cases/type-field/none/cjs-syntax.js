// 확장자가 .js이고 require 문법을 쓴다.
const { basename } = require("node:path");
console.log(JSON.stringify({ ok: true, file: basename(__filename) }));
