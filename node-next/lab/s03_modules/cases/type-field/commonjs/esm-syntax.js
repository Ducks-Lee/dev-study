// 확장자가 .js이고 import 문법만 쓴다(import.meta, export, 맨 위 await는 쓰지 않음).
// package.json의 "type"에 따라 어떻게 실행되는지 본다.
import { sep } from "node:path";
console.log(JSON.stringify({ ok: true, file: "esm-syntax.js", sepLength: sep.length }));
