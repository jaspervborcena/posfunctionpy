import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from auth_middleware import require_auth


class AuthMiddlewareTests(unittest.TestCase):
    def test_existing_bare_decorator_still_sets_verified_user(self):
        @require_auth
        def handler(req):
            return "ok"

        request = SimpleNamespace(method="POST")
        user_data = {"auth_uid": "uid"}
        with patch(
            "auth_middleware.verify_user_auth",
            return_value=(user_data, None),
        ) as verify:
            self.assertEqual(handler(request), "ok")

        self.assertIs(request.user, user_data)
        verify.assert_called_once_with(request, log_identity=True)

    def test_quiet_auth_hides_identity_lookup_details(self):
        @require_auth(log_identity=False, expose_auth_error=False)
        def handler(req):
            return "ok"

        request = SimpleNamespace(method="POST")
        with patch(
            "auth_middleware.verify_user_auth",
            return_value=(None, "User lookup failed: private database detail"),
        ) as verify:
            response = handler(request)

        self.assertEqual(response.status_code, 401)
        body = json.loads(response.response[0])
        self.assertEqual(body["message"], "Authentication failed.")
        self.assertNotIn("private database detail", response.response[0].decode())
        verify.assert_called_once_with(request, log_identity=False)


if __name__ == "__main__":
    unittest.main()
