// 방식 C: Fastify로 만든 같은 서버(표현 계층).
// 경로마다 JSON 스키마를 붙이면 Fastify가 주소 값과 본문을 검증하고, 응답도 스키마에 맞춰 빠르게 JSON으로 바꾼다.
import Fastify, { type FastifyInstance, type FastifyServerOptions } from "fastify";

import { Library, RENT_STATUS } from "./library.ts";
import { errorBody, waitLikeDb } from "./http-shared.ts";

const bookSchema = {
  type: "object",
  properties: { id: { type: "integer" }, title: { type: "string" }, stock: { type: "integer" } },
  required: ["id", "title", "stock"],
} as const;
const errorSchema = {
  type: "object",
  properties: { error: { type: "string" }, message: { type: "string" } },
} as const;

export function createFastifyApp(opts: FastifyServerOptions = {}): FastifyInstance {
  const library = new Library();
  const app = Fastify({ logger: false, ...opts });

  app.get("/books", { schema: { response: { 200: { type: "array", items: bookSchema } } } }, async () => library.list());
  app.get("/books-db", { schema: { response: { 200: { type: "array", items: bookSchema } } } }, async () => {
    await waitLikeDb(20);
    return library.list();
  });
  app.get<{ Params: { id: number } }>(
    "/books/:id",
    {
      schema: {
        // 주소 값 검증: 문자열 "1"을 정수 1로 바꾸고, 1보다 작거나 정수가 아니면 400
        params: { type: "object", properties: { id: { type: "integer", minimum: 1 } }, required: ["id"] },
        response: { 200: bookSchema, 404: errorSchema },
      },
    },
    async (req, reply) => {
      const book = library.find(req.params.id);
      if (!book) return reply.code(404).send(errorBody("not-found", "그런 책이 없다"));
      return book;
    },
  );
  app.get("/boom", async () => {
    await waitLikeDb(1);
    throw new Error("처리 중 예상 못 한 오류");
  });
  app.post<{ Body: { bookId: number } }>(
    "/rentals",
    {
      schema: {
        body: {
          type: "object",
          properties: { bookId: { type: "integer", minimum: 1 } },
          required: ["bookId"],
        },
      },
    },
    async (req, reply) => {
      const result = library.rent(req.body.bookId);
      reply.code(RENT_STATUS[result.kind]);
      return result.kind === "rented" ? result.book : errorBody(result.kind, "대여할 수 없다");
    },
  );

  // 오류 모양을 다른 두 서버와 맞춘다. 이 처리기가 없으면 Fastify 기본 모양({statusCode, code, error, message})으로 나간다.
  app.setErrorHandler((err: { statusCode?: number; validation?: unknown; code?: string; message: string }, _req, reply) => {
    const status = err.statusCode ?? 500;
    if (err.validation) return reply.code(400).send(errorBody("invalid-input", err.message));
    if (status === 413) return reply.code(413).send(errorBody("body-too-large", "본문이 너무 크다"));
    if (err.code === "FST_ERR_CTP_INVALID_MEDIA_TYPE") return reply.code(415).send(errorBody("unsupported-media-type", err.message));
    if (err.code === "FST_ERR_CTP_INVALID_JSON_BODY" || err.code === "FST_ERR_CTP_EMPTY_JSON_BODY") {
      return reply.code(400).send(errorBody("invalid-json", "본문이 올바른 JSON이 아니다"));
    }
    if (status >= 500) app.log.error(err);
    return reply.code(status).send(errorBody(status >= 500 ? "internal" : "bad-request", status >= 500 ? "서버 오류" : err.message));
  });
  app.setNotFoundHandler((_req, reply) => reply.code(404).send(errorBody("not-found", "그런 주소가 없다")));
  return app;
}
