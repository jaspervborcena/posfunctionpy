import unittest
from unittest.mock import patch

from ai_engine import endpoint


class EndpointLimitTests(unittest.TestCase):
    def setUp(self):
        with endpoint._rate_limit_lock:
            endpoint._request_timestamps.clear()

    def test_per_user_rate_limit_releases_requests_after_one_minute(self):
        with patch(
            "ai_engine.endpoint.time.monotonic",
            side_effect=[0, 10, 59, 61],
        ):
            self.assertTrue(endpoint._allow_request("uid-admin", 2))
            self.assertTrue(endpoint._allow_request("uid-admin", 2))
            self.assertFalse(endpoint._allow_request("uid-admin", 2))
            self.assertTrue(endpoint._allow_request("uid-admin", 2))

    def test_rate_limits_are_isolated_per_user(self):
        with patch("ai_engine.endpoint.time.monotonic", return_value=1):
            self.assertTrue(endpoint._allow_request("uid-a", 1))
            self.assertTrue(endpoint._allow_request("uid-b", 1))
            self.assertFalse(endpoint._allow_request("uid-a", 1))


if __name__ == "__main__":
    unittest.main()
