"""조립 지점(gRPC 서버): 설정을 읽고 응용 서비스를 만들어 gRPC 서버에 올린다.

실행(s11_api_styles 폴더): python -m library.grpc_main
- 127.0.0.1:BOOKS_GRPC_PORT(기본 50076)에서 TLS 없이 듣는다(내 컴퓨터 안 실습용)
- 설정이 잘못되면 서버를 켜기 전에 멈춘다(config.py)
"""

import logging
from concurrent import futures

import grpc

from .composition import build
from .config import Settings, load_settings
from .grpc_api import LibraryServicer, add_to_server


def make_server(parts, settings: Settings, address: str | None = None, workers: int = 10) -> tuple[grpc.Server, int]:
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=workers))
    add_to_server(server, LibraryServicer(parts.service, parts.tokens, settings.grpc_event_delay))
    port = server.add_insecure_port(address or f"127.0.0.1:{settings.grpc_port}")
    if port == 0:
        raise RuntimeError(f"gRPC 포트를 열지 못했다({address or settings.grpc_port})")
    return server, port


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    settings = load_settings()
    parts = build(settings)
    server, port = make_server(parts, settings)
    server.start()
    logging.info("gRPC 서버가 127.0.0.1:%s 에서 듣습니다", port)
    try:
        server.wait_for_termination()
    finally:
        server.stop(grace=1)
        if hasattr(parts.repo, "close"):
            parts.repo.close()


if __name__ == "__main__":
    main()
