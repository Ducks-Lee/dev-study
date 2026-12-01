"""설정 검사 시험: 잘못된 값은 서버를 켜기 전에 멈춘다."""
import unittest

from library.config import ConfigError, load_settings

OK = "x" * 32


class Config(unittest.TestCase):
    def test_defaults(self):
        s = load_settings({})
        self.assertEqual((s.store, s.graphql_loader, s.graphql_limits, s.graphql_introspection, s.grpc_port),
                         ("pg", "dataloader", True, False, 50076))
        self.assertGreaterEqual(len(s.jwt_secret.encode()), 32)

    def test_bad_values_stop(self):
        bad = [{"BOOKS_JWT_SECRET": ""}, {"BOOKS_JWT_SECRET": "short"}, {"BOOKS_STORE": ""}, {"BOOKS_STORE": "sqlite"},
               {"BOOKS_GRAPHQL_LOADER": "fast"}, {"BOOKS_GRAPHQL_LIMITS": ""}, {"BOOKS_GRAPHQL_MAX_DEPTH": "0"},
               {"BOOKS_GRAPHQL_MAX_DEPTH": "abc"}, {"BOOKS_GRAPHQL_MAX_COST": "-1"}, {"BOOKS_GRAPHQL_MAX_COST": ""},
               {"BOOKS_GRPC_PORT": "70000"}, {"BOOKS_GRPC_PORT": "0"}, {"BOOKS_GRPC_EVENT_DELAY": "nan"},
               {"BOOKS_GRPC_EVENT_DELAY": "1e309"}, {"BOOKS_GRPC_EVENT_DELAY": "-1"}, {"BOOKS_DATABASE_URL": ""},
               {"BOOKS_DATABASE_URL": "mysql://x"}, {"BOOKS_GRAPHQL_INTROSPECTION": "yes"}]
        for env in bad:
            with self.subTest(env=env), self.assertRaises(ConfigError):
                load_settings({"BOOKS_JWT_SECRET": OK, **env} if "BOOKS_JWT_SECRET" not in env else env)

    def test_good_values(self):
        s = load_settings({"BOOKS_JWT_SECRET": OK, "BOOKS_STORE": "memory", "BOOKS_GRAPHQL_LOADER": "naive",
                           "BOOKS_GRAPHQL_LIMITS": "off", "BOOKS_GRPC_EVENT_DELAY": "0.5"})
        self.assertEqual((s.store, s.graphql_loader, s.graphql_limits, s.grpc_event_delay), ("memory", "naive", False, 0.5))


if __name__ == "__main__":
    unittest.main()
