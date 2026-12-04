// 실험에서 네 가지 서버(순진한 판, 조심한 판, Express, Fastify)를 같은 방법으로 띄우고 끄는 도우미(실험용).
import type { Server } from "node:http";
import type { AddressInfo } from "node:net";
import { createPlainServer } from "../src/plain.ts";
import { createExpressApp } from "../src/express-app.ts";
import { createFastifyApp } from "../src/fastify-app.ts";

export type Kind = "naive" | "careful" | "express" | "fastify";
export const KINDS: Kind[] = ["naive", "careful", "express", "fastify"];

export type Running = { base: string; server: Server; close: () => Promise<void> };

export async function start(kind: Kind, port = 0, opts: { requestTimeoutMs?: number } = {}): Promise<Running> {
  if (kind === "fastify") {
    const app = createFastifyApp();
    await app.listen({ port, host: "127.0.0.1" });
    const server = app.server;
    return { base: `http://127.0.0.1:${(server.address() as AddressInfo).port}`, server, close: () => app.close() };
  }
  const server: Server =
    kind === "express"
      ? createExpressApp().listen(port, "127.0.0.1")
      : createPlainServer({ careful: kind === "careful", ...opts }).listen(port, "127.0.0.1");
  // 포트를 이미 쓰고 있으면(EADDRINUSE) 기다리지 않고 바로 실패한다.
  await new Promise<void>((resolve, reject) => {
    server.once("listening", () => resolve());
    server.once("error", reject);
  });
  return {
    base: `http://127.0.0.1:${(server.address() as AddressInfo).port}`,
    server,
    close: () =>
      new Promise((r) => {
        server.closeAllConnections();
        server.close(() => r());
      }),
  };
}
