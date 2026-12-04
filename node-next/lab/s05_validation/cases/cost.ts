// 실험 5. 큰 배열 검증 비용. 프로세스 하나에서 검증 방식 하나만 잰다(Zod 설정과 JIT 상태가 섞이지 않게).
// 실행: node cases/cost.ts <hand|zod|zod-jitless|ajv|ajv-all> <항목 수> <valid|invalid|last-invalid>
// valid: 모두 맞음. invalid: 모든 책의 stock이 글자("0"–"4"). last-invalid: 마지막 책 하나만 stock이 글자.
// 같은 입력이지만 하는 일은 다르다. zod는 검사한 결과 객체(새 배열)를 만들고, hand와 ajv는 통과 여부만 본다.
// 오류를 RFC 9457 응답으로 바꾸는 비용은 재지 않는다.
// hand와 ajv는 첫 오류에서 멈춘다. zod와 ajv-all은 오류를 모두 모은다(errorCount로 확인).
import { performance } from "node:perf_hooks";
import { Ajv2020 } from "ajv/dist/2020.js";
import { z } from "zod";

const [kind = "zod", nText = "10000", dataKind = "valid"] = process.argv.slice(2);
const N = Number(nText);
if (kind === "zod-jitless") z.config({ jitless: true });

const BookSchema = z.strictObject({ id: z.int().min(1), title: z.string().min(1).max(200), stock: z.int().min(0) });
const BooksSchema = z.array(BookSchema);

const data: unknown[] = Array.from({ length: N }, (_, i) => {
  const bad = dataKind === "invalid" || (dataKind === "last-invalid" && i === N - 1);
  return { id: i + 1, title: `책 ${i + 1}`, stock: bad ? String(i % 5) : i % 5 };
});

function hand(v: unknown): boolean {
  if (!Array.isArray(v)) return false;
  for (const b of v) {
    if (typeof b !== "object" || b === null || Array.isArray(b)) return false;
    const keys = Object.keys(b);
    if (keys.length !== 3 || !("id" in b) || !("title" in b) || !("stock" in b)) return false;
    const { id, title, stock } = b as Record<string, unknown>;
    if (!Number.isSafeInteger(id) || (id as number) < 1) return false;
    // Zod와 ajv는 글자 수를 코드 포인트로 센다(이모지 하나가 1). .length는 UTF-16 단위라 이모지 하나가 2다.
    // 둘을 맞추려고 .length가 200을 넘을 때만 코드 포인트로 다시 센다.
    if (typeof title !== "string" || title.length < 1 || (title.length > 200 && [...title].length > 200)) return false;
    if (!Number.isSafeInteger(stock) || (stock as number) < 0) return false;
  }
  return true;
}

let validate: (v: unknown) => boolean;
let errorCount: () => number = () => 0;
let convertMs = 0;
let compileMs = 0;
if (kind === "ajv" || kind === "ajv-all") {
  // 같은 Zod 스키마에서 JSON 스키마를 만들어 ajv에 넘긴다(규칙을 두 번 쓰지 않으려고).
  const t0 = performance.now();
  const jsonSchema = z.toJSONSchema(BooksSchema, { io: "input" });
  convertMs = performance.now() - t0;
  const t1c = performance.now();
  const ajv = new Ajv2020({ allErrors: kind === "ajv-all" });
  const fn = ajv.compile(jsonSchema);
  compileMs = performance.now() - t1c;
  validate = (v) => fn(v);
  errorCount = () => fn.errors?.length ?? 0;
} else if (kind === "hand") {
  validate = hand;
} else {
  let last = 0;
  validate = (v) => {
    const r = BooksSchema.safeParse(v);
    last = r.success ? 0 : r.error.issues.length;
    return r.success;
  };
  errorCount = () => last;
}

const t1 = performance.now();
const firstResult = validate(data);
const firstMs = performance.now() - t1;
const errors = kind === "hand" ? (firstResult ? 0 : 1) : errorCount();

const WARMUP = 5;
const RUNS = 15;
for (let i = 0; i < WARMUP; i++) validate(data);
const times: number[] = [];
for (let i = 0; i < RUNS; i++) {
  const t = performance.now();
  validate(data);
  times.push(performance.now() - t);
}
times.sort((a, b) => a - b);
const round = (x: number) => Math.round(x * 100) / 100;
console.log(JSON.stringify({ kind, N, dataKind, result: firstResult, errors, convertMs: round(convertMs), compileMs: round(compileMs), firstMs: round(firstMs), medianMs: round(times[Math.floor(RUNS / 2)]!), minMs: round(times[0]!), maxMs: round(times[RUNS - 1]!) }));
