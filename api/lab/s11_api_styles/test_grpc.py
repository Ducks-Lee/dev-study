"""gRPC 표현 계층 시험: 홈 화면, 권한, 상태 코드, 마감 시각(deadline), 스트리밍, 잘못된 바이트."""
import time
import unittest
from dataclasses import replace

import grpc

from library import library_pb2 as pb
from library.grpc_main import make_server
from library.memory_repo import MemoryRepository
from testkit import TOKENS, memory_parts, settings

METHOD = "/library.v1.LibraryService/"


def meta(member_id=1, role="member"):
    return [("authorization", "Bearer " + TOKENS.issue(member_id, role))]


class GrpcCase(unittest.TestCase):
    event_delay = 0.0
    repo_class = MemoryRepository
    workers = 4

    def setUp(self):
        self.server, port = make_server(memory_parts(self.repo_class()), settings(grpc_event_delay=self.event_delay),
                                        address="127.0.0.1:0", workers=self.workers)
        self.server.start()
        self.channel = grpc.insecure_channel(f"127.0.0.1:{port}")
        self.home = self.channel.unary_unary(METHOD + "GetHomeScreen", request_serializer=pb.GetHomeScreenRequest.SerializeToString,
                                             response_deserializer=pb.HomeScreen.FromString)
        self.watch = self.channel.unary_stream(METHOD + "WatchRentalEvents",
                                               request_serializer=pb.WatchRentalEventsRequest.SerializeToString,
                                               response_deserializer=pb.RentalEvent.FromString)
        self.raw = self.channel.unary_unary(METHOD + "GetHomeScreen", request_serializer=None, response_deserializer=None)

    def tearDown(self):
        self.channel.close()
        self.server.stop(None)

    def assertCode(self, call, code):
        with self.assertRaises(grpc.RpcError) as caught:
            call()
        self.assertEqual(caught.exception.code(), code, caught.exception.details())
        return caught.exception


class Unary(GrpcCase):
    def test_home_screen(self):
        reply = self.home(pb.GetHomeScreenRequest(member_id=1), metadata=meta(1), timeout=5)
        self.assertEqual(reply.fee.total, 1400)
        self.assertEqual([r.overdue_days for r in reply.rentals], [11, 0, 3])
        self.assertEqual(len(reply.recommendations), 5)  # recommendation_limit 을 안 보내면 5
        self.assertEqual(reply.rentals[0].book.author.name, "김하늘")

    def test_zero_limit_differs_from_missing(self):
        reply = self.home(pb.GetHomeScreenRequest(member_id=1, recommendation_limit=0), metadata=meta(1), timeout=5)
        self.assertEqual(len(reply.recommendations), 0)

    def test_status_codes(self):
        self.assertCode(lambda: self.home(pb.GetHomeScreenRequest(member_id=1), timeout=5), grpc.StatusCode.UNAUTHENTICATED)
        other = self.assertCode(lambda: self.home(pb.GetHomeScreenRequest(member_id=1), metadata=meta(2), timeout=5),
                                grpc.StatusCode.NOT_FOUND)
        missing = self.assertCode(lambda: self.home(pb.GetHomeScreenRequest(member_id=999), metadata=meta(5, "admin"), timeout=5),
                                  grpc.StatusCode.NOT_FOUND)
        self.assertEqual(other.details(), missing.details())
        self.assertCode(lambda: self.home(pb.GetHomeScreenRequest(member_id=0), metadata=meta(1), timeout=5),
                        grpc.StatusCode.INVALID_ARGUMENT)
        self.assertCode(lambda: self.home(pb.GetHomeScreenRequest(member_id=1, recommendation_limit=21), metadata=meta(1), timeout=5),
                        grpc.StatusCode.INVALID_ARGUMENT)

    def test_bad_metadata(self):
        for value in ("Basic x", "Bearer", "Bearer not-a-jwt", "Bearer " + "a" * 5000):
            with self.subTest(value=value[:15]):
                self.assertCode(lambda: self.home(pb.GetHomeScreenRequest(member_id=1), metadata=[("authorization", value)], timeout=5),
                                grpc.StatusCode.UNAUTHENTICATED)

    def test_bad_bytes_are_invalid_argument(self):
        for data in (b"\xff\xff\xff", b"\x08", b"\x12\x05abc", b"\x0a\x02\xff\xfe"):
            with self.subTest(data=data):
                self.assertCode(lambda: self.raw(data, metadata=meta(1), timeout=5), grpc.StatusCode.INVALID_ARGUMENT)

    def test_unknown_fields_are_ignored(self):
        data = pb.GetHomeScreenRequest(member_id=1).SerializeToString() + b"\x98\x06\x01"  # 번호 99 의 정수 필드
        reply = pb.HomeScreen.FromString(self.raw(data, metadata=meta(1), timeout=5))
        self.assertEqual(reply.member.id, 1)

    def test_unknown_method(self):
        other = self.channel.unary_unary(METHOD + "Nope", request_serializer=None, response_deserializer=None)
        self.assertCode(lambda: other(b"", timeout=5), grpc.StatusCode.UNIMPLEMENTED)


class Broken(MemoryRepository):
    def get_member(self, member_id):
        raise RuntimeError("비밀 내부 사정")


class Masked(GrpcCase):
    repo_class = Broken

    def test_unexpected_error_is_internal_without_detail(self):
        error = self.assertCode(lambda: self.home(pb.GetHomeScreenRequest(member_id=1), metadata=meta(1), timeout=5),
                                grpc.StatusCode.INTERNAL)
        self.assertNotIn("비밀", error.details())


class BrokenSecondEvent(MemoryRepository):
    """두 번째 이벤트의 시각이 비어 있어 메시지를 만들 때 예외가 난다(첫 이벤트는 정상)."""

    def rental_events(self, member_id, after, limit):
        events = super().rental_events(member_id, after, limit)
        return events[:1] + [replace(e, at=None) for e in events[1:]]


class MaskedStream(GrpcCase):
    repo_class = BrokenSecondEvent

    def test_error_after_first_event_is_internal_without_detail(self):
        """2회차 지적 4: 첫 응답을 보낸 뒤 난 예외가 UNKNOWN 과 내부 메시지로 나가던 것을 INTERNAL 로 감춘다."""
        call = self.watch(pb.WatchRentalEventsRequest(member_id=1), metadata=meta(1), timeout=5)
        self.assertGreater(next(call).id, 0)
        error = self.assertCode(lambda: next(call), grpc.StatusCode.INTERNAL)
        self.assertNotIn("isoformat", error.details())


class Streaming(GrpcCase):
    def test_events_stream_in_order(self):
        events = list(self.watch(pb.WatchRentalEventsRequest(member_id=1), metadata=meta(1), timeout=5))
        self.assertEqual([e.id for e in events], sorted(e.id for e in events))
        self.assertEqual({e.kind for e in events}, {"rented", "returned"})
        after = list(self.watch(pb.WatchRentalEventsRequest(member_id=1, after_id=events[1].id), metadata=meta(1), timeout=5))
        self.assertEqual([e.id for e in after], [e.id for e in events[2:]])

    def test_stream_permission(self):
        self.assertCode(lambda: list(self.watch(pb.WatchRentalEventsRequest(member_id=1), metadata=meta(2), timeout=5)),
                        grpc.StatusCode.NOT_FOUND)


class SlowStreaming(GrpcCase):
    event_delay = 0.3

    def test_deadline_cuts_stream(self):
        got = []
        started = time.perf_counter()
        with self.assertRaises(grpc.RpcError) as caught:
            for e in self.watch(pb.WatchRentalEventsRequest(member_id=1), metadata=meta(1), timeout=0.5):
                got.append(e.id)
        self.assertEqual(caught.exception.code(), grpc.StatusCode.DEADLINE_EXCEEDED)
        self.assertLess(time.perf_counter() - started, 2.0)
        self.assertEqual(len(got), 1)  # 0.3초에 하나, 0.5초에 마감

    def test_cancel_during_wait(self):
        call = self.watch(pb.WatchRentalEventsRequest(member_id=1), metadata=meta(1), timeout=5)
        call.cancel()
        self.assertCode(lambda: next(call), grpc.StatusCode.CANCELLED)

    def test_cancel(self):
        call = self.watch(pb.WatchRentalEventsRequest(member_id=1), metadata=meta(1), timeout=5)
        first = next(call)
        call.cancel()
        self.assertGreater(first.id, 0)
        self.assertCode(lambda: next(call), grpc.StatusCode.CANCELLED)


class WaitStopsOnDeadline(GrpcCase):
    """2회차 지적 5: 마감이 지나면 서버도 이벤트 사이 대기를 바로 멈춘다. 작업 스레드를 하나만 두고,
    대기가 계속됐다면(2초) 바로 뒤 단항 호출이 스레드를 얻지 못해 1초 마감에 걸린다."""
    event_delay = 2.0
    workers = 1

    def test_server_wait_ends_with_deadline(self):
        with self.assertRaises(grpc.RpcError):
            list(self.watch(pb.WatchRentalEventsRequest(member_id=1), metadata=meta(1), timeout=0.3))
        started = time.perf_counter()
        reply = self.home(pb.GetHomeScreenRequest(member_id=1), metadata=meta(1), timeout=1.0)
        self.assertEqual(reply.member.id, 1)
        self.assertLess(time.perf_counter() - started, 1.0)


if __name__ == "__main__":
    unittest.main()
