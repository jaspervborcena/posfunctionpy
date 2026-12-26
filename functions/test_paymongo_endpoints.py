import json
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import paymongo_endpoints


class PayMongoTestQrPhTests(unittest.TestCase):
    def setUp(self):
        self.request = SimpleNamespace(
            method="POST",
            headers={},
            get_json=lambda silent=True: {"invoiceNumber": "INV-TEST"},
        )

    def _order(self, total_amount="24.69", payment=None):
        order_reference = MagicMock()
        order_reference.id = "test-order"
        payment_reference = MagicMock()
        payment_reference.get.return_value.exists = False
        order_reference.collection.return_value.document.return_value = payment_reference

        order_snapshot = MagicMock()
        order_snapshot.reference = order_reference
        order_snapshot.to_dict.return_value = {
            "totalAmount": total_amount,
            **({"paymongoTestPayment": payment} if payment is not None else {}),
        }

        firestore_client = MagicMock()
        (
            firestore_client.collection.return_value
            .where.return_value.limit.return_value.get.return_value
        ) = [order_snapshot]
        return firestore_client

    def test_creates_dynamic_qrph_from_order_total(self):
        firestore_client = self._order()
        responses = [
            SimpleNamespace(
                ok=True,
                status_code=200,
                json=lambda: {
                    "data": {
                        "id": "pi_test",
                        "attributes": {"client_key": "client_test"},
                    }
                },
            ),
            SimpleNamespace(
                ok=True,
                status_code=200,
                json=lambda: {"data": {"id": "pm_test"}},
            ),
            SimpleNamespace(
                ok=True,
                status_code=200,
                json=lambda: {
                    "data": {
                        "attributes": {
                            "next_action": {
                                "code": {
                                    "image_url": "data:image/png;base64,qr",
                                    "test_url": "https://paymongo.test/qr",
                                }
                            }
                        }
                    }
                },
            ),
        ]

        with (
            patch.object(
                paymongo_endpoints,
                "PAYMONGO_SECRET_KEY_TEST",
                SimpleNamespace(value="sk_test_example"),
            ),
            patch.object(paymongo_endpoints.firestore, "client", return_value=firestore_client),
            patch.object(paymongo_endpoints.requests, "post", side_effect=responses) as post,
        ):
            response = paymongo_endpoints.paymongo_create_test_qrph(self.request)

        self.assertEqual(response.status_code, 200)
        result = json.loads(response.response[0])
        self.assertEqual(result["paymentIntentId"], "pi_test")
        self.assertEqual(result["qrImageUrl"], "data:image/png;base64,qr")
        self.assertEqual(result["testUrl"], "https://paymongo.test/qr")
        self.assertEqual(result["amount"], 2469)
        self.assertEqual(post.call_count, 3)
        intent_payload = post.call_args_list[0].kwargs["json"]
        self.assertEqual(intent_payload["data"]["attributes"]["amount"], 2469)
        self.assertEqual(
            intent_payload["data"]["attributes"]["payment_method_allowed"],
            ["qrph"],
        )
        self.assertEqual(
            post.call_args_list[1].kwargs["json"]["data"]["attributes"]["expiry_seconds"],
            1800,
        )

    def test_reuses_unexpired_qr_without_calling_paymongo(self):
        cached_payment = {
            "paymentIntentId": "pi_existing",
            "qrImageUrl": "data:image/png;base64,existing",
            "testUrl": "https://paymongo.test/existing",
            "amount": 2469,
            "status": "PENDING",
            "expiresAt": datetime.now(timezone.utc) + timedelta(minutes=10),
        }
        firestore_client = self._order(payment=cached_payment)

        with (
            patch.object(
                paymongo_endpoints,
                "PAYMONGO_SECRET_KEY_TEST",
                SimpleNamespace(value="sk_test_example"),
            ),
            patch.object(paymongo_endpoints.firestore, "client", return_value=firestore_client),
            patch.object(paymongo_endpoints.requests, "post") as post,
        ):
            response = paymongo_endpoints.paymongo_create_test_qrph(self.request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.response[0])["paymentIntentId"], "pi_existing")
        post.assert_not_called()

    def test_does_not_reuse_qr_if_order_total_changed(self):
        cached_payment = {
            "paymentIntentId": "pi_existing",
            "qrImageUrl": "data:image/png;base64,existing",
            "amount": 1000,
            "status": "PENDING",
            "expiresAt": datetime.now(timezone.utc) + timedelta(minutes=10),
        }
        firestore_client = self._order(payment=cached_payment)

        with (
            patch.object(
                paymongo_endpoints,
                "PAYMONGO_SECRET_KEY_TEST",
                SimpleNamespace(value="sk_test_example"),
            ),
            patch.object(paymongo_endpoints.firestore, "client", return_value=firestore_client),
            patch.object(
                paymongo_endpoints,
                "_post_paymongo",
                return_value=(None, 400),
            ) as post,
        ):
            response = paymongo_endpoints.paymongo_create_test_qrph(self.request)

        self.assertEqual(response.status_code, 502)
        post.assert_called_once()

    def test_force_new_bypasses_cached_consumed_qr(self):
        cached_payment = {
            "paymentIntentId": "pi_consumed",
            "qrImageUrl": "data:image/png;base64,consumed",
            "amount": 2469,
            "status": "PENDING",
            "expiresAt": datetime.now(timezone.utc) + timedelta(minutes=10),
        }
        firestore_client = self._order(payment=cached_payment)
        request = SimpleNamespace(
            method="POST",
            headers={},
            get_json=lambda silent=True: {
                "invoiceNumber": "INV-TEST",
                "forceNew": True,
            },
        )

        with (
            patch.object(
                paymongo_endpoints,
                "PAYMONGO_SECRET_KEY_TEST",
                SimpleNamespace(value="sk_test_example"),
            ),
            patch.object(paymongo_endpoints.firestore, "client", return_value=firestore_client),
            patch.object(
                paymongo_endpoints,
                "_post_paymongo",
                return_value=(None, 400),
            ) as post,
        ):
            response = paymongo_endpoints.paymongo_create_test_qrph(request)

        self.assertEqual(response.status_code, 502)
        post.assert_called_once()

    def test_rejects_live_key(self):
        with (
            patch.object(
                paymongo_endpoints,
                "PAYMONGO_SECRET_KEY_TEST",
                SimpleNamespace(value="sk_live_not-allowed"),
            ),
            patch.object(paymongo_endpoints.requests, "post") as post,
        ):
            response = paymongo_endpoints.paymongo_create_test_qrph(self.request)

        self.assertEqual(response.status_code, 503)
        post.assert_not_called()

    def test_rejects_amount_below_one_php(self):
        firestore_client = self._order(total_amount="0.99")
        with (
            patch.object(
                paymongo_endpoints,
                "PAYMONGO_SECRET_KEY_TEST",
                SimpleNamespace(value="sk_test_example"),
            ),
            patch.object(paymongo_endpoints.firestore, "client", return_value=firestore_client),
            patch.object(paymongo_endpoints.requests, "post") as post,
        ):
            response = paymongo_endpoints.paymongo_create_test_qrph(self.request)

        self.assertEqual(response.status_code, 422)
        post.assert_not_called()


class PayMongoTestQrPhStatusTests(unittest.TestCase):
    def setUp(self):
        self.request = SimpleNamespace(
            method="POST",
            headers={},
            get_json=lambda silent=True: {"invoiceNumber": "INV-TEST"},
        )

    def _order(self):
        order_reference = MagicMock()
        order_reference.id = "test-order"
        payment_reference = MagicMock()
        order_reference.collection.return_value.document.return_value = payment_reference

        order_snapshot = MagicMock()
        order_snapshot.reference = order_reference
        order_snapshot.to_dict.return_value = {
            "totalAmount": "24.69",
            "paymongoTestPayment": {
                "paymentIntentId": "pi_test",
                "amount": 2469,
                "status": "PENDING",
            },
        }

        firestore_client = MagicMock()
        (
            firestore_client.collection.return_value
            .where.return_value.limit.return_value.get.return_value
        ) = [order_snapshot]
        return firestore_client

    def test_succeeded_payment_updates_firestore(self):
        firestore_client = self._order()
        paymongo_response = SimpleNamespace(
            ok=True,
            status_code=200,
            json=lambda: {
                "data": {
                    "id": "pi_test",
                    "attributes": {
                        "status": "succeeded",
                        "amount": 2469,
                        "currency": "PHP",
                        "livemode": False,
                    },
                }
            },
        )

        with (
            patch.object(
                paymongo_endpoints,
                "PAYMONGO_SECRET_KEY_TEST",
                SimpleNamespace(value="sk_test_example"),
            ),
            patch.object(paymongo_endpoints.firestore, "client", return_value=firestore_client),
            patch.object(
                paymongo_endpoints.requests,
                "get",
                return_value=paymongo_response,
            ) as get,
        ):
            response = paymongo_endpoints.paymongo_get_test_qrph_status(self.request)

        result = json.loads(response.response[0])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(result["status"], "SUCCEEDED")
        self.assertTrue(result["paid"])
        get.assert_called_once()
        firestore_client.batch.return_value.commit.assert_called_once()

    def test_pending_payment_does_not_report_paid(self):
        firestore_client = self._order()
        paymongo_response = SimpleNamespace(
            ok=True,
            status_code=200,
            json=lambda: {
                "data": {
                    "id": "pi_test",
                    "attributes": {
                        "status": "awaiting_next_action",
                        "amount": 2469,
                        "currency": "PHP",
                        "livemode": False,
                    },
                }
            },
        )

        with (
            patch.object(
                paymongo_endpoints,
                "PAYMONGO_SECRET_KEY_TEST",
                SimpleNamespace(value="sk_test_example"),
            ),
            patch.object(paymongo_endpoints.firestore, "client", return_value=firestore_client),
            patch.object(
                paymongo_endpoints.requests,
                "get",
                return_value=paymongo_response,
            ),
        ):
            response = paymongo_endpoints.paymongo_get_test_qrph_status(self.request)

        result = json.loads(response.response[0])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(result["status"], "PENDING")
        self.assertFalse(result["paid"])


if __name__ == "__main__":
    unittest.main()
