"""표현 계층(gRPC): library.proto 의 LibraryService 를 구현한다. 응용 계층(LibraryService)만 부른다.

만든 코드(library_pb2_grpc.py)의 add_LibraryServiceServicer_to_server 대신 처리기를 직접 등록한다. 이유는 둘이다.
1. 요청 메시지를 읽지 못할 때(잘못된 protobuf 바이트, UTF-8 이 아닌 문자열): grpcio 기본 동작은 INTERNAL 이다.
   INTERNAL 은 HTTP 의 500 에 해당하므로(google/rpc/code.proto 의 HTTP Mapping), 요청 잘못인 INVALID_ARGUMENT 로 바꾼다
2. 예상하지 못한 예외: grpcio 기본 동작은 UNKNOWN 과 함께 "Exception calling application: <예외 메시지>" 를 보낸다.
   내부 사정이 새지 않게 INTERNAL 과 짧은 메시지로 바꾼다(서버 기록에는 남긴다)

오류 대응: NotFound → NOT_FOUND, Unauthenticated → UNAUTHENTICATED, InvalidInput → INVALID_ARGUMENT.
인증: 메타데이터 authorization: Bearer <토큰>(HTTP 헤더와 같은 형식). 연결은 TLS 없는 연결(add_insecure_port)이다.
마감 시각(deadline): 클라이언트가 timeout 을 주면 grpcio 가 시간을 잰다. 마감이 지나면 클라이언트는 곧바로
DEADLINE_EXCEEDED 를 받는다. 서버 쪽에서 이 예제가 멈추는 것은 두 가지뿐이다.
- 단항 호출: 처리를 시작하기 전에 남은 시간이 없으면 시작하지 않는다
- 스트리밍: 이벤트 사이에 기다리는 동안 호출이 끝나면(마감, 클라이언트 취소) context.add_callback 으로 바로 깨어나
  다음 이벤트를 만들지 않는다
이미 시작한 저장소 호출(SQL)은 마감이 지나도 끝까지 돈다. SQL 실행 시간 제한(statement_timeout)을 남은 시간에 맞춰
주지 않았기 때문이다(11-api-styles.md "마감 시각" 절의 한계).
"""

import logging
import threading

import grpc
from google.protobuf.message import DecodeError

from .domain import DEFAULT_RECOMMENDATIONS, DomainError, HomeScreen, InvalidInput, NotFound, Unauthenticated, Viewer
from .services import LibraryService
from .auth_header import bearer_token
from .ports import TokenVerifier
from . import library_pb2 as pb

log = logging.getLogger("library.grpc")
SERVICE_NAME = "library.v1.LibraryService"
STATUS = {NotFound: grpc.StatusCode.NOT_FOUND, Unauthenticated: grpc.StatusCode.UNAUTHENTICATED,
          InvalidInput: grpc.StatusCode.INVALID_ARGUMENT}
_UNREADABLE = object()


def _safe(parse):
    def deserialize(data: bytes):
        try:
            return parse(data)
        except (DecodeError, ValueError, UnicodeDecodeError):
            return _UNREADABLE
    return deserialize


def home_message(h: HomeScreen) -> pb.HomeScreen:
    def book(v):
        return pb.Book(id=v.book.id, title=v.book.title, author=pb.Author(id=v.author.id, name=v.author.name))
    return pb.HomeScreen(
        member=pb.Member(id=h.member.id, name=h.member.name),
        rentals=[pb.RentalItem(id=r.rental.id, due_on=r.rental.due_on.isoformat(), overdue_days=r.overdue_days, book=book(r.book))
                 for r in h.rentals],
        fee=pb.Fee(total=h.fee_total, currency="KRW"),
        recommendations=[book(v) for v in h.recommendations])


class LibraryServicer:
    def __init__(self, service: LibraryService, tokens: TokenVerifier, event_delay: float = 0.0):
        self.svc = service
        self.tokens = tokens
        self.event_delay = event_delay

    def _viewer(self, context) -> Viewer | None:
        values = [v for k, v in context.invocation_metadata() if k == "authorization"]
        if not values:
            return None
        token = bearer_token(values[0])
        if token is None or len(values) > 1:
            raise Unauthenticated("authorization 메타데이터는 'Bearer <토큰>' 하나여야 합니다")
        return self.tokens.verify(token)

    @staticmethod
    def _status(e: Exception) -> tuple[grpc.StatusCode, str]:
        if isinstance(e, DomainError):
            return next((c for t, c in STATUS.items() if isinstance(e, t)), grpc.StatusCode.INVALID_ARGUMENT), str(e)
        log.exception("gRPC 처리 중 예상하지 못한 오류")
        return grpc.StatusCode.INTERNAL, "내부 오류가 났습니다"

    # context.abort 는 예외를 던져 처리를 끝낸다. 그래서 abort 는 try 밖에서 부른다(안에서 부르면 except 가 그 예외를 잡는다)
    def GetHomeScreen(self, request, context):
        if request is _UNREADABLE:
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, "요청 메시지를 읽을 수 없습니다")
        remaining = context.time_remaining()
        if remaining is not None and remaining <= 0:
            context.abort(grpc.StatusCode.DEADLINE_EXCEEDED, "마감 시각이 지났습니다")
        try:
            limit = request.recommendation_limit if request.HasField("recommendation_limit") else DEFAULT_RECOMMENDATIONS
            reply = home_message(self.svc.home_screen(self._viewer(context), request.member_id, limit))
        except Exception as e:
            context.abort(*self._status(e))
        return reply

    def WatchRentalEvents(self, request, context):
        if request is _UNREADABLE:
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, "요청 메시지를 읽을 수 없습니다")
        ended = threading.Event()
        context.add_callback(ended.set)  # 호출이 끝나면(마감, 취소, 정상 종료) grpcio 가 부른다
        try:
            events = self.svc.rental_events(self._viewer(context), request.member_id, request.after_id)
        except Exception as e:
            context.abort(*self._status(e))
        for event in events:
            # 실험용 지연: 이벤트가 천천히 생기는 상황을 흉내 낸다. 기다리는 도중 호출이 끝나면 바로 깨어난다
            if self.event_delay and ended.wait(self.event_delay):
                return
            if not context.is_active():  # 클라이언트가 떠났거나 마감이 지났으면 더 보내지 않는다
                return
            try:  # 첫 이벤트를 보낸 뒤에 난 오류도 같은 규칙으로 바꾼다(내부 메시지가 UNKNOWN 으로 새지 않게)
                message = pb.RentalEvent(id=event.id, book_id=event.book_id, kind=event.kind, at=event.at.isoformat())
            except Exception as e:
                context.abort(*self._status(e))
            yield message


def add_to_server(server: grpc.Server, servicer: LibraryServicer) -> None:
    handlers = {
        "GetHomeScreen": grpc.unary_unary_rpc_method_handler(
            servicer.GetHomeScreen, request_deserializer=_safe(pb.GetHomeScreenRequest.FromString),
            response_serializer=pb.HomeScreen.SerializeToString),
        "WatchRentalEvents": grpc.unary_stream_rpc_method_handler(
            servicer.WatchRentalEvents, request_deserializer=_safe(pb.WatchRentalEventsRequest.FromString),
            response_serializer=pb.RentalEvent.SerializeToString),
    }
    server.add_generic_rpc_handlers((grpc.method_handlers_generic_handler(SERVICE_NAME, handlers),))
