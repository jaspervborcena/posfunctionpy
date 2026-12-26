from __future__ import annotations

import hashlib
import hmac
import json
import math
import time
import uuid
from typing import Any, Dict

import requests
from firebase_admin import firestore
from firebase_functions import https_fn, params
from google.api_core.exceptions import GoogleAPICallError


LALAMOVE_API_BASE = "https://rest.sandbox.lalamove.com"
QUOTATION_PATH = "/v3/quotations"
api_key = params.SecretParam("LALAMOVE_SANDBOX_API_KEY")
api_secret = params.SecretParam("LALAMOVE_SANDBOX_API_SECRET")


def _cors_headers(origin: str | None, methods: str = "POST, OPTIONS") -> Dict[str, str]:
    return {
        "Content-Type": "application/json",
        "Access-Control-Allow-Origin": origin or "*",
        "Access-Control-Allow-Methods": methods,
        "Access-Control-Allow-Headers": "Content-Type, Authorization",
        "Access-Control-Max-Age": "3600",
        "Vary": "Origin",
    }


def _json_response(
    payload: Dict[str, Any],
    status: int = 200,
    origin: str | None = None,
) -> https_fn.Response:
    return https_fn.Response(
        json.dumps(payload),
        status=status,
        headers=_cors_headers(origin),
    )


def _parse_json(req: https_fn.Request) -> Dict[str, Any]:
    body = req.get_json(silent=True)
    return body if isinstance(body, dict) else {}


def _is_coordinates(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    lat = value.get("lat")
    lng = value.get("lng")
    return (
        isinstance(lat, (int, float))
        and not isinstance(lat, bool)
        and math.isfinite(lat)
        and -90 <= lat <= 90
        and isinstance(lng, (int, float))
        and not isinstance(lng, bool)
        and math.isfinite(lng)
        and -180 <= lng <= 180
    )


def _non_empty_string(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _format_branch_address(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if not isinstance(value, dict):
        return ""
    return ", ".join(
        part
        for field in ("street", "city", "state", "zipCode", "country")
        if (part := _non_empty_string(value.get(field)))
    )


def _make_signature(timestamp: str, request_body: str, secret: str) -> str:
    raw_signature = f"{timestamp}\r\nPOST\r\n{QUOTATION_PATH}\r\n\r\n{request_body}"
    return hmac.new(secret.encode(), raw_signature.encode(), hashlib.sha256).hexdigest()


@https_fn.on_request(
    region="asia-east1",
    secrets=[api_key, api_secret],
)
def get_lalamove_quote(req: https_fn.Request) -> https_fn.Response:
    """Get a public Lalamove sandbox delivery quote."""
    origin = req.headers.get("Origin")
    if req.method == "OPTIONS":
        return https_fn.Response("", status=204, headers=_cors_headers(origin))
    if req.method != "POST":
        return _json_response({"error": "Method not allowed"}, 405, origin)

    body = _parse_json(req)
    store_id = _non_empty_string(body.get("storeId"))
    branch_id = _non_empty_string(body.get("branchId"))
    destination = body.get("destination")
    if not isinstance(destination, dict):
        destination = {}
    destination_address = _non_empty_string(destination.get("address"))
    pickup_coordinates = body.get("pickupCoordinates")
    destination_coordinates = destination.get("coordinates")

    if (
        not store_id
        or len(store_id) > 128
        or len(branch_id) > 128
        or not destination_address
        or len(destination_address) > 500
        or not _is_coordinates(pickup_coordinates)
        or not _is_coordinates(destination_coordinates)
    ):
        return _json_response(
            {
                "error": (
                    "A valid store, selected branch, and resolved pickup and "
                    "delivery addresses are required."
                )
            },
            400,
            origin,
        )

    credential_key = api_key.value
    credential_secret = api_secret.value
    if not credential_key or not credential_secret:
        return _json_response(
            {"error": "Lalamove sandbox credentials are not configured on the server."},
            503,
            origin,
        )

    try:
        db = firestore.client()
        store_snapshot = db.collection("stores").document(store_id).get()
        store = store_snapshot.to_dict() or {}
        if not store_snapshot.exists or store.get("status") != "active":
            return _json_response(
                {"error": "Store pickup details could not be found."}, 404, origin
            )

        if branch_id:
            branch_snapshot = db.collection("branches").document(branch_id).get()
            branch = branch_snapshot.to_dict() or {}
            if (
                not branch_snapshot.exists
                or branch.get("isActive") is not True
                or branch.get("storeId") != store_id
                or branch.get("companyId") != store.get("companyId")
            ):
                return _json_response(
                    {"error": "The selected pickup branch could not be found for this store."},
                    404,
                    origin,
                )
            pickup_address = _format_branch_address(branch.get("address"))
        else:
            if not store.get("storeName") or not store.get("branchName"):
                return _json_response(
                    {"error": "The store pickup details are incomplete."}, 422, origin
                )
            pickup_address = _non_empty_string(store.get("address"))

        if not pickup_address:
            return _json_response(
                {"error": "The selected pickup location has no address."}, 422, origin
            )

        request_body = json.dumps(
            {
                "data": {
                    "serviceType": "MOTORCYCLE",
                    "language": "en_PH",
                    "stops": [
                        {
                            "coordinates": {
                                "lat": str(pickup_coordinates["lat"]),
                                "lng": str(pickup_coordinates["lng"]),
                            },
                            "address": pickup_address,
                        },
                        {
                            "coordinates": {
                                "lat": str(destination_coordinates["lat"]),
                                "lng": str(destination_coordinates["lng"]),
                            },
                            "address": destination_address,
                        },
                    ],
                }
            },
            separators=(",", ":"),
        )
        timestamp = str(int(time.time() * 1000))
        request_id = str(uuid.uuid4())
        signature = _make_signature(timestamp, request_body, credential_secret)

        response = requests.post(
            f"{LALAMOVE_API_BASE}{QUOTATION_PATH}",
            headers={
                "Authorization": f"hmac {credential_key}:{timestamp}:{signature}",
                "Market": "PH",
                "Request-ID": request_id,
                "Content-Type": "application/json",
            },
            data=request_body,
            timeout=30,
        )
        try:
            response_body = response.json()
        except ValueError:
            response_body = {}

        if not response.ok:
            print(
                "Lalamove sandbox quotation request was rejected.",
                {"status": response.status_code, "requestId": request_id},
            )
            if response.status_code == 429:
                return _json_response(
                    {"error": "Lalamove sandbox rate limit reached. Please wait and try again."},
                    429,
                    origin,
                )
            return _json_response(
                {
                    "error": (
                        "Lalamove could not provide a quote for this route. "
                        "Check the addresses and try again."
                    )
                },
                502,
                origin,
            )

        if not isinstance(response_body, dict):
            response_body = {}
        quote = response_body.get("data")
        if not isinstance(quote, dict):
            quote = {}
        price_breakdown = quote.get("priceBreakdown")
        if not isinstance(price_breakdown, dict):
            price_breakdown = {}
        try:
            fee = float(price_breakdown.get("total"))
        except (TypeError, ValueError):
            fee = math.nan
        quote_currency = price_breakdown.get("currency")
        quotation_id = quote.get("quotationId")
        if (
            not isinstance(quotation_id, str)
            or not quotation_id
            or not math.isfinite(fee)
            or fee < 0
            or not isinstance(quote_currency, str)
            or not quote_currency
        ):
            print("Lalamove sandbox quotation response was incomplete.")
            return _json_response(
                {"error": "Lalamove returned an incomplete delivery quote. Please try again."},
                502,
                origin,
            )

        return _json_response(
            {
                "quote": {
                    "quotationId": quotation_id,
                    "expiresAt": quote.get("expiresAt"),
                    "serviceType": quote.get("serviceType") or "MOTORCYCLE",
                    "fee": fee,
                    "currency": quote_currency,
                }
            },
            origin=origin,
        )
    except requests.RequestException as error:
        print(f"Lalamove sandbox quotation request failed: {error}")
        return _json_response(
            {"error": "Could not retrieve a Lalamove delivery quote. Please try again."},
            502,
            origin,
        )
    except GoogleAPICallError as error:
        print(f"Lalamove quote Firestore lookup failed: {error}")
        return _json_response(
            {"error": "Could not load pickup details. Please try again."},
            500,
            origin,
        )
