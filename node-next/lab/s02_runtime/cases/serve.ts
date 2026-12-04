// 실험용 서버를 띄운다. 실험 스크립트가 별도 프로세스로 실행한다.
// 실행: node cases/serve.ts 8140
import { createLibraryServer } from "../src/server.ts";

const port = Number(process.argv[2] ?? 8140);
const server = createLibraryServer();
server.listen(port, "127.0.0.1", () => {
  console.log(`ready ${port}`);
});
process.on("SIGTERM", () => server.close(() => process.exit(0)));
