import unittest

from ai_engine.exceptions.ai_exceptions import InvalidRequestError
from ai_engine.models.query_request import DEFAULT_TIME_ZONE, QueryRequest


class QueryRequestTests(unittest.TestCase):
    def test_parses_explicit_and_legacy_default_time_zones(self):
        explicit = QueryRequest.from_payload(
            {"message": "today's sales", "time_zone": "Asia/Manila"},
            max_length=1000,
        )
        legacy = QueryRequest.from_payload(
            {"message": "today's sales"},
            max_length=1000,
        )

        self.assertEqual(explicit.time_zone, "Asia/Manila")
        self.assertEqual(legacy.time_zone, DEFAULT_TIME_ZONE)

    def test_rejects_invalid_time_zone(self):
        with self.assertRaises(InvalidRequestError):
            QueryRequest.from_payload(
                {"message": "today's sales", "time_zone": "not/a-zone"},
                max_length=1000,
            )


if __name__ == "__main__":
    unittest.main()
