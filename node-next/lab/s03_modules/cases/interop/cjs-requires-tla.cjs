// CommonJS에서 맨 위에서 기다리는 ESM을 require한다.
const rules = require("./rules-tla.mjs");
console.log(JSON.stringify({ ok: true, MAX_RENTALS: rules.MAX_RENTALS }));
