// 방식 A: 프레임워크 없이 node:http만으로 만든 서버(표현 계층).
// 같은 주소를 두 판으로 만든다.
//   - 순진한 판(careful: false): 처음 짜면 흔히 이렇게 짠다. 본문 크기 제한, JSON 오류 처리, async 오류 처리, 느린 클라이언트 대비가 없다.
//   - 조심한 판(careful: true): 위 네 가지를 직접 챙긴다. 프레임워크가 대신 해 주는 일이 무엇인지 보려고 만든다.
import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";

import { Library, RENT_STATUS } from "./library.ts";
import { errorBody, parseBookId, readRentInput, waitLikeDb } from "./http-shared.ts";

export type PlainOptions = {
  careful: boolean;
  bodyLimit?: number; // 조심한 판에서만 쓴다. 기본 1MiB(Fastify 기본값과 같게)
  requestTimeoutMs?: number; // 조심한 판에서만 쓴다. 요청 전체를 받는 데 허락하는 시간
};

class BodyTooLarge extends Error {}
class BodyAborted extends Error {}

function send(res: ServerResponse, status: number, body: unknown, extra: Record<string, string> = {}) {
  res.writeHead(status, { "content-type": "application/json; charset=utf-8", ...extra });
  res.end(JSON.stringify(body));
}

// 순진한 판의 본문 읽기: 조각을 끝까지 모두 이어 붙인다. 크기 제한이 없다.
// 빠뜨린 것이 더 있다: 조각(Buffer)마다 따로 글자로 바꾸므로, 한글 한 글자의 바이트가 두 조각에 걸치면 깨진다.
// 연결이 중간에 끊기면 "end"가 오지 않아 이 Promise는 끝나지 않는다.
// 시험에서 쓰려고 내보낸다. 대상은 IncomingMessage처럼 data와 end를 내는 읽기 스트림이면 된다.
export function readBodyNaive(req: NodeJS.ReadableStream): Promise<string> {
  return new Promise((resolve) => {
    let text = "";
    req.on("data", (chunk: Buffer) => (text += chunk));
    req.on("end", () => resolve(text));
  });
}

// 조심한 판의 본문 읽기: 바이트(Buffer) 그대로 모았다가 마지막에 한 번만 글자로 바꾼다(한글이 조각에 걸쳐도 안 깨진다).
// Content-Length가 있으면 그 값으로 먼저 거절하고, 없으면(chunked 전송) 받은 바이트를 세다가 제한을 넘는 순간 멈춘다.
// 연결이 중간에 끊기면 BodyAborted로 끝낸다.
export function readBodyLimited(
  req: NodeJS.ReadableStream & { headers?: Record<string, string | string[] | undefined> },
  limit: number,
): Promise<Buffer> {
  return new Promise((resolve, reject) => {
    // Content-Length가 이미 제한보다 크면 한 바이트도 읽지 않고 거절한다.
    const declared = Number(req.headers?.["content-length"] ?? "0");
    if (declared > limit) return reject(new BodyTooLarge());
    const chunks: Buffer[] = [];
    let size = 0;
    req.on("data", (chunk: Buffer) => {
      size += chunk.length;
      if (size > limit) {
        req.removeAllListeners("data");
        req.pause();
        return reject(new BodyTooLarge());
      }
      chunks.push(chunk);
    });
    let ended = false;
    req.on("end", () => {
      ended = true;
      resolve(Buffer.concat(chunks));
    });
    req.on("error", () => reject(new BodyAborted()));
    req.on("close", () => {
      if (!ended) reject(new BodyAborted()); // 이미 끝났거나 거절한 Promise에는 아무 일도 일어나지 않는다
    });
  });
}

// Content-Type의 미디어 유형이 application/json인지 본다. 대소문자를 가리지 않고, ";" 뒤의 charset 같은 값은 무시한다.
export function isJsonContentType(header: string | undefined): boolean {
  return (header ?? "").split(";")[0]!.trim().toLowerCase() === "application/json";
}

export function createPlainServer(opts: PlainOptions): Server {
  const library = new Library();
  const limit = opts.bodyLimit ?? 1024 * 1024;

  const handle = async (req: IncomingMessage, res: ServerResponse) => {
    const url = new URL(req.url ?? "/", "http://localhost");
    const path = url.pathname;
    const method = req.method ?? "GET";

    // 주소 나누기: 프레임워크의 라우터가 하는 일을 if와 정규식으로 한다.
    if (method === "GET" && path === "/books") return send(res, 200, library.list());
    if (method === "GET" && path === "/books-db") {
      await waitLikeDb(20);
      return send(res, 200, library.list());
    }
    const one = /^\/books\/([^/]+)$/.exec(path);
    if (method === "GET" && one) {
      const id = parseBookId(one[1]!);
      if (id === undefined) return send(res, 400, errorBody("invalid-book-id", "책 번호는 1 이상의 정수여야 한다"));
      const book = library.find(id);
      return book ? send(res, 200, book) : send(res, 404, errorBody("not-found", "그런 책이 없다"));
    }
    if (method === "GET" && path === "/boom") {
      await waitLikeDb(1);
      throw new Error("처리 중 예상 못 한 오류");
    }
    if (path === "/rentals") {
      if (method !== "POST") return send(res, 405, errorBody("method-not-allowed", "POST만 받는다"), { allow: "POST" });
      let parsed: unknown;
      if (!opts.careful) {
        // 순진한 판: 잘못된 JSON이면 JSON.parse가 던진다. 아무도 잡지 않는다.
        parsed = JSON.parse(await readBodyNaive(req));
      } else {
        if (!isJsonContentType(req.headers["content-type"])) {
          return send(res, 415, errorBody("unsupported-media-type", "Content-Type은 application/json이어야 한다"));
        }
        let raw: Buffer;
        try {
          raw = await readBodyLimited(req, limit);
        } catch (e) {
          if (e instanceof BodyTooLarge) {
            // 남은 본문을 더 읽지 않도록 응답 뒤 연결을 닫는다.
            return send(res, 413, errorBody("body-too-large", `본문은 ${limit}바이트까지 받는다`), { connection: "close" });
          }
          throw e;
        }
        try {
          parsed = JSON.parse(raw.toString("utf8"));
        } catch {
          return send(res, 400, errorBody("invalid-json", "본문이 올바른 JSON이 아니다"));
        }
      }
      const input = readRentInput(parsed);
      if ("error" in input) return send(res, 400, input);
      const result = library.rent(input.bookId);
      return send(res, RENT_STATUS[result.kind], result.kind === "rented" ? result.book : errorBody(result.kind, "대여할 수 없다"));
    }
    return send(res, 404, errorBody("not-found", "그런 주소가 없다"));
  };

  if (!opts.careful) {
    // 순진한 판: async 함수를 그대로 넘긴다. 안에서 던진 오류는 거절된 Promise가 되고, node:http는 그것을 보지 않는다.
    return createServer(handle);
  }
  const server = createServer(
    {
      // 요청 전체(머리글과 본문)를 받는 데 허락하는 시간. Node.js 기본값은 300,000ms(5분)이다.
      requestTimeout: opts.requestTimeoutMs ?? 30_000,
      headersTimeout: Math.min(opts.requestTimeoutMs ?? 30_000, 60_000),
      // 시간 초과를 확인하는 간격. 기본 30,000ms라서 짧은 제한을 시험하려면 같이 줄여야 한다.
      connectionsCheckingInterval: 200,
    },
    (req, res) => {
      handle(req, res).catch((e: unknown) => {
        if (e instanceof BodyAborted || req.socket.destroyed) {
          // 클라이언트가 먼저 끊었다(시간 초과로 서버가 끊은 경우 포함). 응답을 보낼 곳이 없다.
          console.error("연결이 끊겨 처리를 멈춤:", req.method, req.url);
          return void res.destroy();
        }
        console.error("처리 중 오류:", req.method, req.url, e instanceof Error ? e.message : e);
        if (!res.headersSent) send(res, 500, errorBody("internal", "서버 오류"));
        else res.destroy();
      });
    },
  );
  return server;
}
