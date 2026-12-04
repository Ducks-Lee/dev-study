// 실험 2. 다른 프로세스에 띄운 서버의 /books/from-db(100ms 기다림)를 부른다.
// ① 10번을 하나씩 차례로 ② 10번을 한꺼번에(Promise.all) ③ 1,000번을 한꺼번에.
// 실행: node cases/io_overlap.ts http://127.0.0.1:8140
const base = process.argv[2] ?? "http://127.0.0.1:8140";
const call = async () => {
  const res = await fetch(`${base}/books/from-db`);
  if (res.status !== 200) throw new Error(`상태 코드 ${res.status}`);
  await res.arrayBuffer();
};
const timed = async (f: () => Promise<unknown>) => {
  const t = performance.now();
  await f();
  return Math.round(performance.now() - t);
};

await call(); // 연결 준비를 빼기 위한 첫 요청
const sequential10 = await timed(async () => {
  for (let i = 0; i < 10; i++) await call();
});
const parallel10 = await timed(() => Promise.all(Array.from({ length: 10 }, call)));
await fetch(`${base}/stats?reset=1`).then((r) => r.arrayBuffer());
const parallel1000 = await timed(() => Promise.all(Array.from({ length: 1000 }, call)));
// 서버 안에서 100ms를 함께 기다린 요청이 가장 많을 때 몇 개였는지 서버에 묻는다.
const { maxWaiting } = (await (await fetch(`${base}/stats`)).json()) as { maxWaiting: number };
console.log(JSON.stringify({ sequential10, parallel10, parallel1000, maxWaiting1000: maxWaiting }));
