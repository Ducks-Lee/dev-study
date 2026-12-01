"""세 방식(REST 여러 번, REST 묶음, GraphQL, 저장해 둔 GraphQL, gRPC)이 같은 화면 데이터를 돌려주는지 본다.

보장하는 범위(2회차 지적 7): Parity 는 예제 데이터에서 "성공한 응답을 화면 모양으로 맞춘 결과"가 같은지만 본다.
화면 모양으로 맞출 때 통화(currency)는 버리므로, 통화와 숫자 범위, 인증 실패는 BeyondScreen 에서 방식마다 따로 본다.
"""
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import grpc

import clients
from library import library_pb2 as pb, library_pb2_grpc
from library.clock import FixedClock
from library.composition import Parts
from library.domain import Rental
from library.grpc_main import make_server
from library.memory_repo import MemoryRepository
from library.services import LibraryService
from testkit import TOKENS, auth, client, memory_parts, settings


def all_styles(c, stub, member_id, token, limit):
    headers = {"Authorization": "Bearer " + token}
    with ThreadPoolExecutor(4) as pool:
        return {
            "rest_multi_sequential": clients.rest_multi_sequential(c, member_id, headers, limit),
            "rest_multi_waves": clients.rest_multi_waves(c, member_id, headers, pool, limit),
            "rest_bff": clients.rest_bff(c, member_id, headers, limit),
            "graphql_post": clients.graphql_post(c, member_id, headers, limit),
            "graphql_persisted": clients.graphql_persisted(c, member_id, headers, limit),
            "grpc_unary": clients.grpc_unary(stub, member_id, token, limit),
        }


class Parity(unittest.TestCase):
    def check(self, parts, member_id, token, limit):
        server, port = make_server(parts, settings(), address="127.0.0.1:0", workers=4)
        server.start()
        try:
            with client(parts) as c, grpc.insecure_channel(f"127.0.0.1:{port}") as channel:
                results = all_styles(c, library_pb2_grpc.LibraryServiceStub(channel), member_id, token, limit)
        finally:
            server.stop(None)
        expected = results["rest_bff"].screen
        for name, result in results.items():
            with self.subTest(style=name):
                self.assertEqual(result.screen, expected)
        return results

    def test_member_1(self):
        results = self.check(memory_parts(), 1, TOKENS.issue(1), 5)
        self.assertEqual(results["rest_bff"].screen["fee_total"], 1400)
        # 회원 1 + 대여 1 + 책 3 + 저자(대여 3명 + 추천에서 새로 나온 0명) + 연체료 1 + 추천 1 = 10
        self.assertEqual(results["rest_multi_sequential"].requests, 10)
        self.assertEqual(results["rest_multi_waves"].requests, 10)

    def test_member_without_rentals_and_large_limit(self):
        self.check(memory_parts(), 3, TOKENS.issue(3), 20)

    def test_admin_view(self):
        self.check(memory_parts(), 2, TOKENS.issue(5, "admin"), 0)

    def test_same_401_family_for_no_token(self):
        with client() as c:
            self.assertEqual(c.get("/screens/home/1").status_code, 401)
            body = c.post("/graphql", json={"query": "{ member(id: 1) { id } }"}).json()
            self.assertEqual(body["errors"][0]["extensions"]["code"], "UNAUTHENTICATED")
            self.assertEqual(c.get("/members/1", headers=auth(1)).status_code, 200)



class BeyondScreen(unittest.TestCase):
    """화면 동등성 시험이 다루지 않는 것: 통화, 숫자 범위, 인증 실패. 방식마다 기대값을 따로 적는다."""

    def serve(self, parts):
        server, port = make_server(parts, settings(), address="127.0.0.1:0", workers=2)
        server.start()
        self.addCleanup(server.stop, None)
        channel = grpc.insecure_channel(f"127.0.0.1:{port}")
        self.addCleanup(channel.close)
        return library_pb2_grpc.LibraryServiceStub(channel)

    def test_currency_is_krw_everywhere(self):
        parts = memory_parts()
        stub = self.serve(parts)
        with client(parts) as c:
            self.assertEqual(c.get("/members/1/fee", headers=auth(1)).json()["currency"], "KRW")
            self.assertEqual(c.get("/screens/home/1", headers=auth(1)).json()["fee"]["currency"], "KRW")
            body = c.post("/graphql", json={"query": "{ member(id: 1) { fee { currency } } }"}, headers=auth(1)).json()
            self.assertEqual(body["data"]["member"]["fee"]["currency"], "KRW")
        reply = stub.GetHomeScreen(pb.GetHomeScreenRequest(member_id=1), metadata=[("authorization", "Bearer " + TOKENS.issue(1))],
                                   timeout=5)
        self.assertEqual(reply.fee.currency, "KRW")

    def test_no_token_is_unauthenticated_in_every_style(self):
        parts = memory_parts()
        stub = self.serve(parts)
        with client(parts) as c:
            self.assertEqual(c.get("/screens/home/1").status_code, 401)
            self.assertEqual(c.get("/members/1/fee").status_code, 401)
            body = c.post("/graphql", json={"query": "{ member(id: 1) { id } }"}).json()
            self.assertEqual(body["errors"][0]["extensions"]["code"], "UNAUTHENTICATED")
        with self.assertRaises(grpc.RpcError) as caught:
            stub.GetHomeScreen(pb.GetHomeScreenRequest(member_id=1), timeout=5)
        self.assertEqual(caught.exception.code(), grpc.StatusCode.UNAUTHENTICATED)

    def test_fee_over_32_bits_differs_by_style(self):
        """연체료가 2^31-1 을 넘으면 REST(JSON 숫자)와 gRPC(int64)는 그대로 주고, GraphQL Int(32비트)는 오류를 낸다.
        11-api-styles.md 의 "숫자 범위" 문단에 적은 차이를 시험으로 고정한다."""
        repo = MemoryRepository()
        repo.rentals += [Rental(100 + i, 1, 1, date(2026, 11, 1), date(2026, 11, 15), None) for i in range(5)]
        parts = Parts(LibraryService(repo, FixedClock(date(9999, 12, 31))), TOKENS, repo)
        stub = self.serve(parts)
        with client(parts) as c:
            rest_total = c.get("/members/1/fee", headers=auth(1)).json()["total"]
            self.assertGreater(rest_total, 2**31 - 1)
            body = c.post("/graphql", json={"query": "{ member(id: 1) { fee { total } } }"}, headers=auth(1)).json()
            self.assertIsNone(body["data"]["member"])
            self.assertIn("Int cannot represent", body["errors"][0]["message"])
        reply = stub.GetHomeScreen(pb.GetHomeScreenRequest(member_id=1), metadata=[("authorization", "Bearer " + TOKENS.issue(1))],
                                   timeout=5)
        self.assertEqual(reply.fee.total, rest_total)


if __name__ == "__main__":
    unittest.main()
