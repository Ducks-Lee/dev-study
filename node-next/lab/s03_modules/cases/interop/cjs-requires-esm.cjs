// CommonJS에서 ESM을 require한다.
const rules = require("./rules.mjs");
console.log(JSON.stringify({ ok: true, MAX_RENTALS: rules.MAX_RENTALS, canRent2: rules.canRent(2) }));
