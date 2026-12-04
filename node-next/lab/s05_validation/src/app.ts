// Fastify 서버(표현 계층). 검증은 Fastify 스키마 대신 Zod로 처리 함수 맨 앞에서 한다.
// 흐름: 본문 읽기(Fastify) → Zod로 모양 검사(표현) → 도메인 호출(Library.rent) → 결과 종류를 상태 코드로.
import Fastify, { type FastifyInstance, type FastifyReply } from "fastify";

import { Library, type RentResult } from "./library.ts";
import { BookIdParam, ListQuery, NoQuery, RentBody } from "./schemas.ts";
import { problem, validationProblem, type Located, type Problem } from "./problem.ts";

// 오류 문장을 고를 때 "칸이 없음"과 "타입이 다름"을 구분하려고 보낸 값을 오류에 담게 한다(응답에는 넣지 않는다).
const REPORT = { reportInput: true } as const;

const RENT_STATUS: Record<RentResult["kind"], number> = { rented: 201, not_found: 404, out_of_stock: 409 };

function sendProblem(reply: FastifyReply, p: Problem): FastifyReply {
  return reply.code(p.status).type("application/problem+json").send(p);
}

export function createApp(library = new Library(), opts: { acceptTextPlain?: boolean } = {}): FastifyInstance {
  // 본문 크기 제한은 4단계에서 본 Fastify 기본값(1MiB)을 그대로 둔다.
  const app = Fastify({ logger: false });
  // Fastify는 text/plain 본문도 기본으로 글자로 읽는다. 그대로 두면 text/plain 요청이 Zod까지 가서
  // "객체가 아니다"(422)가 되고, Content-Type을 고치라는 415가 나가지 않는다(실험 2-3). 그래서 JSON만 받게 지운다.
  if (opts.acceptTextPlain !== true) app.removeContentTypeParser("text/plain");

  app.get("/books", async (req, reply) => {
    const q = ListQuery.safeParse(req.query, REPORT);
    if (!q.success) return sendProblem(reply, validationProblem([{ where: "query", issues: q.error.issues }]));
    let books = library.list();
    if (q.data.available !== undefined) books = books.filter((b) => (b.stock > 0) === q.data.available);
    const start = (q.data.page - 1) * q.data.size;
    return books.slice(start, start + q.data.size);
  });

  app.get<{ Params: { id: string } }>("/books/:id", async (req, reply) => {
    const located: Located[] = [];
    const id = BookIdParam.safeParse(req.params.id, REPORT);
    if (!id.success) located.push({ where: "path", issues: id.error.issues.map((i) => ({ ...i, path: ["id"] })) });
    // 이 주소는 쿼리를 받지 않는다. 모르는 쿼리가 오면 주소 오류와 함께 한 번에 알려 준다.
    const q = NoQuery.safeParse(req.query, REPORT);
    if (!q.success) located.push({ where: "query", issues: q.error.issues });
    if (located.length > 0 || !id.success) return sendProblem(reply, validationProblem(located));
    const book = library.find(id.data);
    if (!book) return sendProblem(reply, problem(404, `책 ${id.data}번은 없습니다`));
    return book;
  });

  app.post("/rentals", async (req, reply) => {
    // 본문과 쿼리를 둘 다 검사하고, 틀린 것을 한 응답에 모은다. 이 주소는 쿼리를 받지 않는다.
    const body = RentBody.safeParse(req.body, REPORT);
    const q = NoQuery.safeParse(req.query, REPORT);
    if (!body.success || !q.success) {
      return sendProblem(reply, validationProblem([
        { where: "body", issues: body.error?.issues ?? [] },
        { where: "query", issues: q.error?.issues ?? [] },
      ]));
    }
    // 여기부터 body.data의 타입은 { bookId: number; memberId: string; days: number }다. days는 기본값 14가 채워져 있다.
    const result = library.rent(body.data);
    if (result.kind === "rented") return reply.code(201).send(result.rental);
    if (result.kind === "not_found") return sendProblem(reply, problem(404, `책 ${body.data.bookId}번은 없습니다`));
    return sendProblem(
      reply,
      problem(RENT_STATUS.out_of_stock, `책 ${body.data.bookId}번은 남은 권수가 없어 빌릴 수 없습니다`, {
        typeSlug: "out-of-stock",
        title: "남은 권수가 없습니다",
        extra: { bookId: body.data.bookId, stock: 0 },
      }),
    );
  });

  // 본문을 읽는 단계의 오류(Fastify가 만든 것)도 같은 RFC 9457 모양으로 바꾼다.
  app.setErrorHandler((err: { statusCode?: number; code?: string; message: string }, _req, reply) => {
    if (err.code === "FST_ERR_CTP_INVALID_MEDIA_TYPE") {
      return sendProblem(reply, problem(415, "요청 본문은 JSON이어야 합니다. Content-Type: application/json 헤더를 붙여 보내세요", {
        typeSlug: "unsupported-media-type",
        title: "지원하지 않는 본문 형식입니다",
      }));
    }
    if (err.code === "FST_ERR_CTP_INVALID_JSON_BODY" || err.code === "FST_ERR_CTP_EMPTY_JSON_BODY") {
      return sendProblem(reply, problem(400, "요청 본문이 올바른 JSON이 아닙니다", { typeSlug: "malformed-json", title: "JSON 문법 오류입니다" }));
    }
    if (err.statusCode === 413) return sendProblem(reply, problem(413, "본문이 너무 큽니다"));
    // 그 밖에 Fastify가 4xx로 정한 오류(예: 본문 길이가 Content-Length와 다름)는 상태 코드를 지키고 모양만 바꾼다.
    // Fastify 내부 문장은 그대로 보내지 않는다.
    if (err.statusCode !== undefined && err.statusCode >= 400 && err.statusCode < 500) {
      return sendProblem(reply, problem(err.statusCode, "요청을 읽을 수 없습니다. 요청의 머리글과 본문을 확인하세요"));
    }
    // 예상하지 못한 오류: 원인은 응답에 넣지 않는다.
    return sendProblem(reply, problem(500, "서버에서 예상하지 못한 오류가 났습니다"));
  });
  app.setNotFoundHandler((_req, reply) => sendProblem(reply, problem(404, "그런 주소가 없습니다")));
  return app;
}
