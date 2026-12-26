from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Dict

import requests
from firebase_admin import firestore
from firebase_functions import https_fn, params
from google.api_core.exceptions import GoogleAPICallError
from requests.auth import HTTPBasicAuth


PAYMONGO_API_BASE = "https://api.paymongo.com/v1"
PAYMONGO_MAX_AMOUNT_CENTAVOS = 2_147_483_647
PAYMONGO_QR_EXPIRY_SECONDS = 1800
PAYMONGO_SECRET_KEY_TEST = params.SecretParam("PAYMONGO_SECRET_KEY_TEST")


def _cors_headers(origin: str | None, methods: str = "POST, OPTIONS") -> Dict[str, str]:
    return {
        "Content-Type": "application/json",
        "Access-Control-Allow-Origin": origin or "*",
        "Access-Control-Allow-Methods": methods,
        "Access-Control-Allow-Headers": "Content-Type",
        "Access-Control-Max-Age": "3600",
        "Vary": "Origin",
    }


def _json_response(
    payload: Dict[str, Any],
    status: int = 200,
    origin: str | None = None,
) -> https_fn.Response:
    return https_fn.Response(json.dumps(payload), status=status, headers=_cors_headers(origin))


def _parse_json(req: https_fn.Request) -> Dict[str, Any]:
    body = req.get_json(silent=True)
    return body if isinstance(body, dict) else {}


def _amount_in_centavos(value: Any) -> int:
    try:
        amount = Decimal(str(value))
        if not amount.is_finite():
            raise ValueError("The order total is invalid.")
        amount = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        centavos = int(amount * 100)
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("The order total is invalid.")

    if centavos < 100 or centavos > PAYMONGO_MAX_AMOUNT_CENTAVOS:
        raise ValueError("The order total is outside PayMongo's supported amount range.")
    return centavos


def _read_paymongo_response(response: requests.Response) -> Dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _post_paymongo(
    path: str,
    payload: Dict[str, Any],
    idempotency_key: str,
    secret_key: str,
) -> tuple[Dict[str, Any] | None, int | None]:
    response = requests.post(
        f"{PAYMONGO_API_BASE}{path}",
        json=payload,
        auth=HTTPBasicAuth(secret_key, ""),
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Idempotency-Key": idempotency_key,
        },
        timeout=30,
    )
    body = _read_paymongo_response(response)
    if not response.ok:
        errors = body.get("errors")
        error_code = None
        if isinstance(errors, list) and errors and isinstance(errors[0], dict):
            error_code = errors[0].get("code")
        print(
            "PayMongo test QRPh request was rejected.",
            {"path": path, "status": response.status_code, "errorCode": error_code},
        )
        return None, response.status_code
    return body, None


def _get_paymongo(
    path: str,
    secret_key: str,
) -> tuple[Dict[str, Any] | None, int | None]:
    response = requests.get(
        f"{PAYMONGO_API_BASE}{path}",
        auth=HTTPBasicAuth(secret_key, ""),
        headers={"Accept": "application/json"},
        timeout=15,
    )
    body = _read_paymongo_response(response)
    if not response.ok:
        errors = body.get("errors")
        error_code = None
        if isinstance(errors, list) and errors and isinstance(errors[0], dict):
            error_code = errors[0].get("code")
        print(
            "PayMongo test QRPh status request was rejected.",
            {"path": path, "status": response.status_code, "errorCode": error_code},
        )
        return None, response.status_code
    return body, None


def _is_unexpired_payment(payment: Any, now: datetime, amount: int) -> bool:
    if not isinstance(payment, dict):
        return False
    if (
        str(payment.get("status", "")).lower() != "pending"
        or not payment.get("paymentIntentId")
        or not payment.get("qrImageUrl")
        or payment.get("amount") != amount
    ):
        return False

    expires_at = payment.get("expiresAt")
    if not isinstance(expires_at, datetime):
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at > now


def _payment_response(payment: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "paymentIntentId": payment["paymentIntentId"],
        "qrImageUrl": payment["qrImageUrl"],
        "testUrl": payment.get("testUrl"),
        "amount": payment["amount"],
        "currency": "PHP",
        "expiresAt": payment["expiresAt"].isoformat(),
    }


@https_fn.on_request(
    region="asia-east1",
    timeout_sec=120,
    secrets=[PAYMONGO_SECRET_KEY_TEST],
)
def paymongo_create_test_qrph(req: https_fn.Request) -> https_fn.Response:
    """Create or reuse a PayMongo test-mode QR Ph payment for a Firestore order."""
    origin = req.headers.get("Origin")
    if req.method == "OPTIONS":
        return https_fn.Response("", status=204, headers=_cors_headers(origin))
    if req.method != "POST":
        return _json_response({"error": "Method not allowed."}, 405, origin)

    body = _parse_json(req)
    invoice_number = body.get("invoiceNumber")
    if (
        not isinstance(invoice_number, str)
        or not invoice_number.strip()
        or len(invoice_number) > 128
    ):
        return _json_response({"error": "A valid invoiceNumber is required."}, 400, origin)
    invoice_number = invoice_number.strip()
    force_new = body.get("forceNew", False)
    if not isinstance(force_new, bool):
        return _json_response({"error": "forceNew must be a boolean."}, 400, origin)

    secret_key = PAYMONGO_SECRET_KEY_TEST.value
    if not secret_key:
        return _json_response(
            {"error": "PayMongo test credentials are not configured on the server."},
            503,
            origin,
        )
    if not secret_key.startswith("sk_test_"):
        print("PayMongo test QRPh endpoint requires a test-mode secret key.")
        return _json_response(
            {"error": "This endpoint only accepts PayMongo test-mode credentials."},
            503,
            origin,
        )

    try:
        db = firestore.client()
        matching_orders = list(
            db.collection("orders")
            .where("invoiceNumber", "==", invoice_number)
            .limit(2)
            .get()
        )
        if not matching_orders:
            return _json_response({"error": "Order not found for this invoice number."}, 404, origin)
        if len(matching_orders) > 1:
            return _json_response(
                {"error": "This invoice number matches multiple orders."},
                409,
                origin,
            )

        order_snapshot = matching_orders[0]
        order_ref = order_snapshot.reference
        order = order_snapshot.to_dict() or {}
        try:
            amount = _amount_in_centavos(order.get("totalAmount"))
        except ValueError as error:
            return _json_response({"error": str(error)}, 422, origin)

        now = datetime.now(timezone.utc)
        cached_payment = order.get("paymongoTestPayment")
        if not force_new and _is_unexpired_payment(cached_payment, now, amount):
            return _json_response(_payment_response(cached_payment), origin=origin)

        half_hour_bucket = int(time.time() // 1800)
        attempt_id = str(uuid.uuid4()) if force_new else str(half_hour_bucket)
        request_reference = str(
            uuid.uuid5(
                uuid.NAMESPACE_URL,
                f"paymongo-qrph-test:{order_ref.id}:{invoice_number}:{amount}:{attempt_id}",
            )
        )
        intent_response, upstream_status = _post_paymongo(
            "/payment_intents",
            {
                "data": {
                    "attributes": {
                        "amount": amount,
                        "currency": "PHP",
                        "payment_method_allowed": ["qrph"],
                        "description": f"POS order {invoice_number}",
                        "metadata": {
                            "invoice_number": invoice_number,
                            "order_id": order_ref.id,
                        },
                    }
                }
            },
            request_reference,
            secret_key,
        )
        if intent_response is None:
            status = 429 if upstream_status == 429 else 502
            return _json_response(
                {"error": "PayMongo could not create a QR payment for this order."},
                status,
                origin,
            )

        intent_data = intent_response.get("data")
        intent_attributes = intent_data.get("attributes") if isinstance(intent_data, dict) else None
        payment_intent_id = intent_data.get("id") if isinstance(intent_data, dict) else None
        if (
            not isinstance(payment_intent_id, str)
            or not payment_intent_id
            or not isinstance(intent_attributes, dict)
            or not isinstance(intent_attributes.get("client_key"), str)
        ):
            print("PayMongo returned an incomplete Payment Intent response.")
            return _json_response(
                {"error": "PayMongo returned an incomplete payment response."},
                502,
                origin,
            )

        method_response, upstream_status = _post_paymongo(
            "/payment_methods",
            {
                "data": {
                    "attributes": {
                        "type": "qrph",
                        "expiry_seconds": PAYMONGO_QR_EXPIRY_SECONDS,
                        "metadata": {
                            "invoice_number": invoice_number,
                            "order_id": order_ref.id,
                        },
                    }
                }
            },
            str(uuid.uuid5(uuid.NAMESPACE_URL, f"{request_reference}:payment-method")),
            secret_key,
        )
        if method_response is None:
            status = 429 if upstream_status == 429 else 502
            return _json_response(
                {"error": "PayMongo could not create a QR payment method."},
                status,
                origin,
            )

        method_data = method_response.get("data")
        payment_method_id = method_data.get("id") if isinstance(method_data, dict) else None
        if not isinstance(payment_method_id, str) or not payment_method_id:
            print("PayMongo returned an incomplete Payment Method response.")
            return _json_response(
                {"error": "PayMongo returned an incomplete payment response."},
                502,
                origin,
            )

        attach_response, upstream_status = _post_paymongo(
            f"/payment_intents/{payment_intent_id}/attach",
            {"data": {"attributes": {"payment_method": payment_method_id}}},
            str(uuid.uuid5(uuid.NAMESPACE_URL, f"{request_reference}:attach")),
            secret_key,
        )
        if attach_response is None:
            status = 429 if upstream_status == 429 else 502
            return _json_response(
                {"error": "PayMongo could not attach the QR payment method."},
                status,
                origin,
            )

        attached_data = attach_response.get("data")
        attached_attributes = (
            attached_data.get("attributes") if isinstance(attached_data, dict) else None
        )
        next_action = (
            attached_attributes.get("next_action")
            if isinstance(attached_attributes, dict)
            else None
        )
        code = next_action.get("code") if isinstance(next_action, dict) else None
        qr_image_url = code.get("image_url") if isinstance(code, dict) else None
        test_url = code.get("test_url") if isinstance(code, dict) else None
        if not isinstance(qr_image_url, str) or not qr_image_url:
            print("PayMongo returned an incomplete QR Ph response.")
            return _json_response(
                {"error": "PayMongo returned a payment response without a QR image."},
                502,
                origin,
            )

        expires_at = datetime.now(timezone.utc) + timedelta(
            seconds=PAYMONGO_QR_EXPIRY_SECONDS
        )
        payment = {
            "paymentIntentId": payment_intent_id,
            "paymentMethodId": payment_method_id,
            "amount": amount,
            "currency": "PHP",
            "status": "PENDING",
            "qrImageUrl": qr_image_url,
            "testUrl": test_url if isinstance(test_url, str) else None,
            "expiresAt": expires_at,
            "requestReference": request_reference,
            "createdAt": firestore.SERVER_TIMESTAMP,
        }
        batch = db.batch()
        batch.set(
            order_ref.collection("paymongoPayments").document(payment_intent_id),
            payment,
        )
        batch.update(order_ref, {"paymongoTestPayment": payment})
        batch.commit()

        return _json_response(_payment_response(payment), origin=origin)
    except requests.RequestException as error:
        print(f"PayMongo test QRPh request failed: {error}")
        return _json_response(
            {"error": "Could not connect to PayMongo. Please try again."},
            502,
            origin,
        )
    except GoogleAPICallError as error:
        print(f"PayMongo QR Firestore operation failed: {error}")
        return _json_response(
            {"error": "Could not load or update the order. Please try again."},
            500,
            origin,
        )


@https_fn.on_request(
    region="asia-east1",
    timeout_sec=60,
    secrets=[PAYMONGO_SECRET_KEY_TEST],
)
def paymongo_get_test_qrph_status(req: https_fn.Request) -> https_fn.Response:
    """Retrieve PayMongo test status for the current QR payment on an order."""
    origin = req.headers.get("Origin")
    if req.method == "OPTIONS":
        return https_fn.Response("", status=204, headers=_cors_headers(origin))
    if req.method != "POST":
        return _json_response({"error": "Method not allowed."}, 405, origin)

    invoice_number = _parse_json(req).get("invoiceNumber")
    if (
        not isinstance(invoice_number, str)
        or not invoice_number.strip()
        or len(invoice_number) > 128
    ):
        return _json_response({"error": "A valid invoiceNumber is required."}, 400, origin)
    invoice_number = invoice_number.strip()

    secret_key = PAYMONGO_SECRET_KEY_TEST.value
    if not secret_key:
        return _json_response(
            {"error": "PayMongo test credentials are not configured on the server."},
            503,
            origin,
        )
    if not secret_key.startswith("sk_test_"):
        print("PayMongo test QRPh status endpoint requires a test-mode secret key.")
        return _json_response(
            {"error": "This endpoint only accepts PayMongo test-mode credentials."},
            503,
            origin,
        )

    try:
        db = firestore.client()
        matching_orders = list(
            db.collection("orders")
            .where("invoiceNumber", "==", invoice_number)
            .limit(2)
            .get()
        )
        if not matching_orders:
            return _json_response({"error": "Order not found for this invoice number."}, 404, origin)
        if len(matching_orders) > 1:
            return _json_response(
                {"error": "This invoice number matches multiple orders."},
                409,
                origin,
            )

        order_snapshot = matching_orders[0]
        order_ref = order_snapshot.reference
        order = order_snapshot.to_dict() or {}
        payment = order.get("paymongoTestPayment")
        if not isinstance(payment, dict) or not isinstance(payment.get("paymentIntentId"), str):
            return _json_response(
                {"error": "No PayMongo test payment exists for this order."},
                404,
                origin,
            )

        try:
            expected_amount = _amount_in_centavos(order.get("totalAmount"))
        except ValueError as error:
            return _json_response({"error": str(error)}, 422, origin)
        if payment.get("amount") != expected_amount:
            return _json_response(
                {"error": "The order amount changed after this QR was created."},
                409,
                origin,
            )

        payment_intent_id = payment["paymentIntentId"]
        response_data, upstream_status = _get_paymongo(
            f"/payment_intents/{payment_intent_id}",
            secret_key,
        )
        if response_data is None:
            status = 404 if upstream_status == 404 else 502
            return _json_response(
                {"error": "Could not retrieve payment status from PayMongo."},
                status,
                origin,
            )

        intent = response_data.get("data")
        attributes = intent.get("attributes") if isinstance(intent, dict) else None
        if (
            not isinstance(intent, dict)
            or intent.get("id") != payment_intent_id
            or not isinstance(attributes, dict)
            or attributes.get("livemode") is not False
            or attributes.get("amount") != expected_amount
            or attributes.get("currency") != "PHP"
        ):
            print("PayMongo returned a test Payment Intent that did not match the order.")
            return _json_response(
                {"error": "PayMongo returned an invalid payment status response."},
                502,
                origin,
            )

        paymongo_status = attributes.get("status")
        status_map = {
            "awaiting_next_action": "PENDING",
            "awaiting_payment_method": "FAILED",
            "processing": "PENDING",
            "succeeded": "SUCCEEDED",
            "canceled": "CANCELED",
        }
        if not isinstance(paymongo_status, str) or paymongo_status not in status_map:
            print("PayMongo returned an unrecognized Payment Intent status.")
            return _json_response(
                {"error": "PayMongo returned an unrecognized payment status."},
                502,
                origin,
            )

        payment_status = status_map[paymongo_status]
        if (
            payment.get("status") != payment_status
            or payment.get("paymongoStatus") != paymongo_status
        ):
            payment_updates = {
                "status": payment_status,
                "paymongoStatus": paymongo_status,
                "updatedAt": firestore.SERVER_TIMESTAMP,
            }
            if payment_status == "SUCCEEDED":
                payment_updates["paidAt"] = firestore.SERVER_TIMESTAMP

            batch = db.batch()
            batch.update(
                order_ref,
                {
                    "paymongoTestPayment.status": payment_status,
                    "paymongoTestPayment.paymongoStatus": paymongo_status,
                    "paymongoTestPayment.updatedAt": firestore.SERVER_TIMESTAMP,
                    **(
                        {"paymongoTestPayment.paidAt": firestore.SERVER_TIMESTAMP}
                        if payment_status == "SUCCEEDED"
                        else {}
                    ),
                },
            )
            batch.update(
                order_ref.collection("paymongoPayments").document(payment_intent_id),
                payment_updates,
            )
            batch.commit()

        return _json_response(
            {
                "paymentIntentId": payment_intent_id,
                "status": payment_status,
                "paymongoStatus": paymongo_status,
                "paid": payment_status == "SUCCEEDED",
            },
            origin=origin,
        )
    except requests.RequestException as error:
        print(f"PayMongo test QRPh status request failed: {error}")
        return _json_response(
            {"error": "Could not connect to PayMongo. Please try again."},
            502,
            origin,
        )
    except GoogleAPICallError as error:
        print(f"PayMongo QR status Firestore operation failed: {error}")
        return _json_response(
            {"error": "Could not load or update the order. Please try again."},
            500,
            origin,
        )
