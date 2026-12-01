"""세 방식(REST 여러 번, REST 묶음, GraphQL, 저장해 둔 GraphQL, gRPC)이 같은 화면 데이터를 돌려주는지 본다."""
import unittest
from concurrent.futures import ThreadPoolExecutor

import grpc

import clients
from library import library_pb2_grpc
from library.grpc_main import make_server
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


if __name__ == "__main__":
    unittest.main()
