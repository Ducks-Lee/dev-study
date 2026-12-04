// 실험 3-2, 3-3: Fastify 플러그인의 캡슐화와 기본 로그.
// 결과를 JSON 한 줄로 찍는다.
import Fastify, { type FastifyInstance } from "fastify";
import fp from "fastify-plugin";
import { Writable } from "node:stream";

// 플러그인 하나: 꾸밈(decorate)으로 값 하나를 붙이고, 요청마다 도는 훅(onRequest)을 하나 단다.
async function rentalsPlugin(app: FastifyInstance) {
  app.decorate("rentalRule", { maxBooks: 3 });
  app.addHook("onRequest", async (_req, reply) => {
    reply.header("x-rentals-hook", "ran");
  });
  app.get("/rentals/rule", async () => ({ seesRule: app.hasDecorator("rentalRule") }));
}

async function check(wrap: boolean) {
  const app = Fastify();
  await app.register(wrap ? fp(rentalsPlugin) : rentalsPlugin);
  app.get("/books", async () => ({ seesRule: app.hasDecorator("rentalRule") }));
  await app.ready();
  const inside = await app.inject({ url: "/rentals/rule" });
  const outside = await app.inject({ url: "/books" });
  await app.close();
  return {
    insideSeesRule: inside.json().seesRule,
    insideHook: inside.headers["x-rentals-hook"] ?? null,
    outsideSeesRule: outside.json().seesRule,
    outsideHook: outside.headers["x-rentals-hook"] ?? null,
  };
}

const encapsulated = await check(false);
const withFastifyPlugin = await check(true);

// 로그: logger를 켜면 요청마다 두 줄(받음, 끝남)이 JSON으로 나온다. 줄을 모아 모양만 본다.
const lines: Record<string, unknown>[] = [];
const sink = new Writable({
  write(chunk, _enc, cb) {
    for (const l of String(chunk).split("\n")) if (l.trim()) lines.push(JSON.parse(l));
    cb();
  },
});
const logged = Fastify({ logger: { stream: sink } });
logged.get("/books", async () => []);
await logged.ready();
await logged.inject({ url: "/books" });
await logged.close();
const reqLines = lines.filter((l) => "reqId" in l);
console.log(
  JSON.stringify({
    encapsulated,
    withFastifyPlugin,
    logLinesPerRequest: reqLines.length,
    logMessages: reqLines.map((l) => l.msg),
    logKeys: [...new Set(reqLines.flatMap((l) => Object.keys(l)))].sort(),
    hasResponseTime: reqLines.some((l) => typeof l.responseTime === "number"),
  }),
);
