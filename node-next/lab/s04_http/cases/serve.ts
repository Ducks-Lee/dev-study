// 처리량 실험용: 서버 하나를 별도 프로세스로 띄운다. 준비되면 "ready <포트>"를 찍는다.
// 쓰는 법: node cases/serve.ts <careful|express|fastify> <포트>
import { start, type Kind } from "./servers.ts";

const kind = process.argv[2] as Kind;
const port = Number(process.argv[3]);
const run = await start(kind, port);
console.log(`ready ${new URL(run.base).port}`);
// 실험 스크립트는 child.kill()로 끈다. Windows에서는 이것이 강제 종료라 아래 정리 코드가 돌지 않을 수 있다.
// 리눅스나 macOS에서 SIGTERM으로 끌 때를 위해 남겨 둔다.
process.on("SIGTERM", () => void run.close().then(() => process.exit(0)));
