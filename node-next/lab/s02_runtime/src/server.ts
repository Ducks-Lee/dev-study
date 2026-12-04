// 도서 대여 서버의 아주 작은 판. node:http만 쓴다(프레임워크는 4단계에서 비교한다).
// 이 파일은 요청을 받아 주소별로 나누고 응답을 만드는 일(표현 계층)만 한다. 계산과 대기는 work.ts에 있다.
import { createServer, type Server } from "node:http";

import { hashAsync, hashSync, waitLikeDb } from "./work.ts";

const BOOKS = [
  { id: 1, title: "객체지향의 사실과 오해", stock: 2 },
  { id: 2, title: "데이터 중심 애플리케이션 설계", stock: 0 },
];

export function createLibraryServer(): Server {
  // /books/from-db에서 지금 기다리는 요청 수와, 그 수가 가장 컸던 값. 실험 2에서 서버 안에서 몇 개가 함께 기다렸는지 본다.
  let waiting = 0;
  let maxWaiting = 0;
  return createServer(async (req, res) => {
    const send = (status: number, body: unknown) => {
      res.writeHead(status, { "content-type": "application/json; charset=utf-8" });
      res.end(JSON.stringify(body));
    };
    let url: URL;
    try {
      url = new URL(req.url ?? "/", "http://localhost");
    } catch {
      return send(400, { error: "bad-url" });
    }
    try {
      switch (url.pathname) {
        case "/books": // 곧바로 답하는 가벼운 요청
          return send(200, BOOKS);
        case "/books/from-db": // DB를 100ms 기다리는 요청(흉내)
          waiting++;
          maxWaiting = Math.max(maxWaiting, waiting);
          try {
            await waitLikeDb(100);
          } finally {
            waiting--;
          }
          return send(200, BOOKS);
        case "/stats": // 실험용: 함께 기다린 요청 수의 최댓값을 알려 주고, reset=1이면 0으로 되돌린다
          if (url.searchParams.get("reset") === "1") maxWaiting = 0;
          return send(200, { maxWaiting, threadpoolSize: process.env.UV_THREADPOOL_SIZE ?? "기본값" });
        case "/login-sync": // 해시를 이벤트 루프에서 직접 계산
          return send(200, { hash: hashSync(url.searchParams.get("pw") ?? "") });
        case "/login-async": // 해시를 스레드 묶음에 맡김
          return send(200, { hash: await hashAsync(url.searchParams.get("pw") ?? "") });
        default:
          return send(404, { error: "not-found" });
      }
    } catch {
      return send(500, { error: "internal" });
    }
  });
}
