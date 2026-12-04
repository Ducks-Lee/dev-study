// 방식 B: Express로 만든 같은 서버(표현 계층).
// Express 5 기준. express.json()은 본문을 읽고 JSON으로 바꾼다(기본 크기 제한 100kb).
import express, { type ErrorRequestHandler, type Express } from "express";

import { Library, RENT_STATUS } from "./library.ts";
import { errorBody, parseBookId, readRentInput, waitLikeDb } from "./http-shared.ts";

export function createExpressApp(): Express {
  const library = new Library();
  const app = express();
  app.disable("x-powered-by");
  app.use(express.json()); // 미들웨어 1: 본문 읽기. 순서가 중요하다(아래 경로보다 먼저)

  app.get("/books", (_req, res) => {
    res.json(library.list());
  });
  app.get("/books-db", async (_req, res) => {
    await waitLikeDb(20);
    res.json(library.list());
  });
  app.get("/books/:id", (req, res) => {
    const id = parseBookId(req.params.id);
    if (id === undefined) return void res.status(400).json(errorBody("invalid-book-id", "책 번호는 1 이상의 정수여야 한다"));
    const book = library.find(id);
    if (!book) return void res.status(404).json(errorBody("not-found", "그런 책이 없다"));
    res.json(book);
  });
  app.get("/boom", async () => {
    await waitLikeDb(1);
    throw new Error("처리 중 예상 못 한 오류"); // Express 5는 거절된 Promise를 오류 처리 미들웨어로 넘긴다
  });
  app.post("/rentals", (req, res) => {
    const input = readRentInput(req.body);
    if ("error" in input) return void res.status(400).json(input);
    const result = library.rent(input.bookId);
    res.status(RENT_STATUS[result.kind]).json(result.kind === "rented" ? result.book : errorBody(result.kind, "대여할 수 없다"));
  });
  app.use((_req, res) => {
    res.status(404).json(errorBody("not-found", "그런 주소가 없다"));
  });

  // 오류 처리 미들웨어: 인자가 4개다. 모든 경로 뒤에 둬야 한다.
  const onError: ErrorRequestHandler = (err, _req, res, _next) => {
    // express.json()이 만든 오류는 status(400, 413 등)와 type을 가진다.
    const status = typeof err?.status === "number" ? err.status : 500;
    if (status === 413) return void res.status(413).json(errorBody("body-too-large", "본문이 너무 크다"));
    if (err?.type === "entity.parse.failed") return void res.status(400).json(errorBody("invalid-json", "본문이 올바른 JSON이 아니다"));
    if (status >= 500) console.error("처리 중 오류:", err instanceof Error ? err.message : err);
    res.status(status).json(errorBody(status >= 500 ? "internal" : "bad-request", status >= 500 ? "서버 오류" : "잘못된 요청"));
  };
  app.use(onError);
  return app;
}
