// CommonJS에서 import()로 가져오면 Promise를 받으므로 맨 위에서 기다리는 ESM도 가져올 수 있다.
import("./rules-tla.mjs").then((rules) => console.log(JSON.stringify({ ok: true, MAX_RENTALS: rules.MAX_RENTALS })));
