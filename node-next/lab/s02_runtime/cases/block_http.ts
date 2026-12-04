// 실험 1-2. 로그인 요청 4개를 한꺼번에 보내고 10ms 뒤에 책 목록을 하나 보낸다.
// 해시를 이벤트 루프에서 계산하는 서버(sync)와 스레드 묶음에 맡기는 서버(async)에서 책 목록이 얼마나 걸리는지 잰다.
// 실행: node cases/block_http.ts http://127.0.0.1:8140 sync
const base = process.argv[2] ?? "http://127.0.0.1:8140";
const mode = process.argv[3] === "async" ? "async" : "sync";
const get = async (path: string) => {
  const t = performance.now();
  const res = await fetch(`${base}${path}`);
  await res.arrayBuffer();
  if (res.status !== 200) throw new Error(`${path} 상태 코드 ${res.status}`);
  return performance.now() - t;
};
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

await get("/books"); // 연결 준비
await get(`/login-${mode}?pw=warm`);
const booksAloneMs = await get("/books"); // 로그인 없이 책 목록만 보낼 때(기준)
const logins = Array.from({ length: 4 }, (_, i) => get(`/login-${mode}?pw=pw${i}`));
await sleep(10);
const booksMs = await get("/books");
const loginMs = await Promise.all(logins);
const r1 = (n: number) => Math.round(n * 10) / 10;
console.log(JSON.stringify({ mode, booksAloneMs: r1(booksAloneMs), booksMs: r1(booksMs), slowestLoginMs: r1(Math.max(...loginMs)) }));
