import json
import logging
import threading
import time
from collections import deque

from firebase_functions import https_fn, params

from ai_engine.config.settings import get_settings
from ai_engine.exceptions.ai_exceptions import (
    AccessDeniedError,
    ConfigurationError,
    InvalidPlanError,
    InvalidRequestError,
    LLMProviderError,
    QueryExecutionError,
    QueryTimeoutError,
)
from ai_engine.llm.provider import create_provider
from ai_engine.models.query_request import QueryRequest
from ai_engine.security.permissions import resolve_store_scope
from ai_engine.services.ai_reporting_service import AIReportingService
from ai_engine.services.query_executor import BigQueryExecutor
from auth_middleware import require_auth

logger = logging.getLogger(__name__)
AI_LLM_API_KEY = params.SecretParam("AI_LLM_API_KEY")
AI_LLM_BASE_URL = params.SecretParam("AI_LLM_BASE_URL")
AI_LLM_PROVIDER = params.SecretParam("AI_LLM_PROVIDER")
AI_LLM_MODEL = params.SecretParam("AI_LLM_MODEL")
AI_REPORTING_ENABLED = params.SecretParam("AI_REPORTING_ENABLED")
_semaphore_lock = threading.Lock()
_request_semaphore: threading.BoundedSemaphore | None = None
_request_semaphore_limit: int | None = None
_rate_limit_lock = threading.Lock()
_request_timestamps: dict[str, deque[float]] = {}


def _response(
    payload: dict,
    status: int,
    origin: str | None = None,
) -> https_fn.Response:
    return https_fn.Response(
        "" if status == 204 else json.dumps(payload, allow_nan=False),
        status=status,
        headers={
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": origin or "*",
            "Access-Control-Allow-Methods": "POST, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type, Authorization",
            "Access-Control-Max-Age": "3600",
            "Vary": "Origin",
        },
    )


def _get_request_semaphore(limit: int) -> threading.BoundedSemaphore:
    global _request_semaphore, _request_semaphore_limit
    with _semaphore_lock:
        if _request_semaphore is None or _request_semaphore_limit != limit:
            _request_semaphore = threading.BoundedSemaphore(limit)
            _request_semaphore_limit = limit
        return _request_semaphore


def _allow_request(user_id: str, limit: int) -> bool:
    now = time.monotonic()
    with _rate_limit_lock:
        timestamps = _request_timestamps.setdefault(user_id, deque())
        while timestamps and now - timestamps[0] >= 60:
            timestamps.popleft()
        if len(timestamps) >= limit:
            return False
        timestamps.append(now)
        return True


def _error_response(error: Exception, origin: str | None) -> https_fn.Response:
    if isinstance(error, InvalidRequestError):
        return _response({"success": False, "error": str(error)}, 400, origin)
    if isinstance(error, AccessDeniedError):
        return _response({"success": False, "error": "Access denied."}, 403, origin)
    if isinstance(error, InvalidPlanError):
        return _response(
            {"success": False, "error": "The reporting request is not supported."},
            422,
            origin,
        )
    if isinstance(error, ConfigurationError):
        logger.error("AI reporting configuration is incomplete: %s", error)
        return _response(
            {
                "success": False,
                "error": str(error),
                "errorCode": error.code,
            },
            503,
            origin,
        )
    if isinstance(error, LLMProviderError):
        logger.warning(
            "AI reporting planner request failed: %s",
            json.dumps(
                {
                    "status": error.provider_status,
                    "error": {
                        "message": error.provider_error_message,
                        "type": error.provider_error_type,
                        "param": error.provider_error_param,
                        "code": error.provider_error_code,
                    },
                    "errorCode": error.code,
                },
                allow_nan=False,
                sort_keys=True,
            ),
        )
        payload = {
            "success": False,
            "error": str(error),
            "errorCode": error.code,
        }
        if error.provider_status is not None:
            payload["providerStatus"] = error.provider_status
        return _response(payload, 502, origin)
    if isinstance(error, QueryTimeoutError):
        return _response(
            {"success": False, "error": "The reporting query timed out."},
            504,
            origin,
        )
    if isinstance(error, QueryExecutionError):
        return _response(
            {"success": False, "error": "The reporting query could not be completed."},
            500,
            origin,
        )
    raise error


@https_fn.on_request(
    region="asia-east1",
    timeout_sec=90,
    secrets=[
        AI_LLM_API_KEY,
        AI_LLM_BASE_URL,
        AI_LLM_PROVIDER,
        AI_LLM_MODEL,
        AI_REPORTING_ENABLED,
    ],
)
@require_auth(log_identity=False, expose_auth_error=False)
def ai_query(req: https_fn.Request) -> https_fn.Response:
    origin = req.headers.get("Origin")
    if req.method == "OPTIONS":
        return _response({}, 204, origin)
    if req.method != "POST":
        return _response(
            {"success": False, "error": "Method not allowed."},
            405,
            origin,
        )

    try:
        try:
            enabled_secret = AI_REPORTING_ENABLED.value
        except ValueError as error:
            raise ConfigurationError(
                "AI_REPORTING_ENABLED secret is unavailable.",
                code="ai_reporting_enabled_secret_unavailable",
            ) from error
        try:
            provider_base_url_secret = AI_LLM_BASE_URL.value
        except ValueError as error:
            raise ConfigurationError(
                "AI_LLM_BASE_URL secret is unavailable.",
                code="llm_base_url_secret_unavailable",
            ) from error
        try:
            provider_secret = AI_LLM_PROVIDER.value
        except ValueError as error:
            raise ConfigurationError(
                "AI_LLM_PROVIDER secret is unavailable.",
                code="llm_provider_secret_unavailable",
            ) from error
        try:
            model_secret = AI_LLM_MODEL.value
        except ValueError as error:
            raise ConfigurationError(
                "AI_LLM_MODEL secret is unavailable.",
                code="llm_model_secret_unavailable",
            ) from error
        settings = get_settings(
            enabled_secret=enabled_secret,
            provider_secret=provider_secret,
            provider_base_url_secret=provider_base_url_secret,
            model_secret=model_secret,
        )
        if not settings.enabled:
            return _response(
                {"success": False, "error": "AI reporting is disabled."},
                503,
                origin,
            )
        store_scope = resolve_store_scope(req.user)
        user_id = req.user.get("auth_uid")
        if not isinstance(user_id, str) or not user_id:
            raise AccessDeniedError("AI reporting access is not permitted.")
        if not _allow_request(user_id, settings.max_requests_per_minute):
            return _response(
                {"success": False, "error": "Reporting request rate limit exceeded."},
                429,
                origin,
            )

        request = QueryRequest.from_payload(
            req.get_json(silent=True),
            settings.max_request_length,
        )
        semaphore = _get_request_semaphore(settings.max_concurrent_requests)
        if not semaphore.acquire(blocking=False):
            return _response(
                {"success": False, "error": "Too many reporting requests."},
                429,
                origin,
            )
        try:
            try:
                api_key = AI_LLM_API_KEY.value
            except ValueError as error:
                raise ConfigurationError(
                    "AI_LLM_API_KEY secret is unavailable.",
                    code="llm_api_key_secret_unavailable",
                ) from error
            provider = create_provider(settings, api_key)
            service = AIReportingService(settings, provider, BigQueryExecutor())
            return _response(
                service.run(req.user, request, store_scope).to_dict(),
                200,
                origin,
            )
        finally:
            semaphore.release()
    except (
        AccessDeniedError,
        ConfigurationError,
        InvalidPlanError,
        InvalidRequestError,
        LLMProviderError,
        QueryExecutionError,
    ) as error:
        return _error_response(error, origin)
