// CommonJS도 처음 한 번만 실행하고 결과를 저장해 둔다. 저장소(require.cache)에서 지우면 다시 실행된다.
const a = require("./counter.cjs");
a.value += 1;
const b = require("./counter.cjs");
const loadsBefore = globalThis.counterLoads;
delete require.cache[require.resolve("./counter.cjs")];
const c = require("./counter.cjs");
console.log(JSON.stringify({ loadsBeforeDelete: loadsBefore, sameObject: a === b, bValue: b.value, loadsAfterDelete: globalThis.counterLoads, cValue: c.value }));
