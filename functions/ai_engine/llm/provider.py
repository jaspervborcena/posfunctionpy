import json
from datetime import date
from typing import Any, Protocol
from urllib.parse import urlparse

import requests

from ai_engine.exceptions.ai_exceptions import ConfigurationError, LLMProviderError
from ai_engine.semantic.registry import (
    FILTERABLE_FIELDS,
    GROUPABLE_FIELDS,
    REPORTING_ENTITIES,
    SORTABLE_FIELDS,
)
from ai_engine.config.settings import AIReportingSettings
from ai_engine.llm.prompts import build_system_prompt


class QueryPlanProvider(Protocol):
    def create_plan(
        self,
        question: str,
        today: date,
        time_zone: str = "Asia/Manila",
    ) -> dict[str, Any]:
        ...


def _enum_schema(values: set[str] | frozenset[str] | list[str]) -> dict[str, Any]:
    return {"type": "string", "enum": sorted(values)}


def _plan_schema() -> dict[str, Any]:
    entity = REPORTING_ENTITIES["sales_items"]
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "status": {"type": "string", "enum": ["ready", "clarification"]},
            "clarification": {"type": ["string", "null"]},
            "title": {"type": "string"},
            "entity": {"type": ["string", "null"], "enum": ["sales_items", None]},
            "metrics": {
                "type": "array",
                "items": _enum_schema(set(entity.metrics)),
            },
            "dimensions": {
                "type": "array",
                "items": _enum_schema(GROUPABLE_FIELDS),
            },
            "filters": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "field": _enum_schema(FILTERABLE_FIELDS),
                        "operator": {"type": "string", "enum": ["eq", "in"]},
                        "value": {
                            "anyOf": [
                                {"type": "string"},
                                {"type": "array", "items": {"type": "string"}},
                            ]
                        },
                    },
                    "required": ["field", "operator", "value"],
                },
            },
            "date_range": {
                "type": ["object", "null"],
                "additionalProperties": False,
                "properties": {
                    "start_date": {"type": "string", "format": "date"},
                    "end_date": {"type": "string", "format": "date"},
                },
                "required": ["start_date", "end_date"],
            },
            "sort": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "field": _enum_schema(SORTABLE_FIELDS),
                        "direction": {"type": "string", "enum": ["asc", "desc"]},
                    },
                    "required": ["field", "direction"],
                },
            },
            "limit": {"type": "integer"},
        },
        "required": [
            "status",
            "clarification",
            "title",
            "entity",
            "metrics",
            "dimensions",
            "filters",
            "date_range",
            "sort",
            "limit",
        ],
    }


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON keys are not allowed.")
        result[key] = value
    return result


def _provider_error_fields(
    response: requests.Response,
    api_key: str,
) -> tuple[str | None, str | None, str | None, str | None]:
    try:
        payload = response.json()
    except ValueError:
        return None, None, None, None
    if not isinstance(payload, dict) or not isinstance(payload.get("error"), dict):
        return None, None, None, None

    error = payload["error"]
    error_type = error.get("type")
    code = error.get("code")
    param = error.get("param")
    message = error.get("message")
    return (
        _safe_provider_error_field(error_type, api_key, 100),
        _safe_provider_error_field(param, api_key, 100),
        _safe_provider_error_field(code, api_key, 100),
        _safe_provider_error_field(message, api_key, 1000),
    )


def _safe_provider_error_field(
    value: Any,
    api_key: str,
    max_length: int,
) -> str | None:
    if not isinstance(value, str):
        return None
    sanitized = value.replace("\r", " ").replace("\n", " ").strip()
    if api_key:
        sanitized = sanitized.replace(api_key, "[REDACTED]")
    return sanitized[:max_length] or None


def _is_model_error(code: str | None, param: str | None, message: str) -> bool:
    code = code.lower() if code else None
    param = param.lower() if param else None
    message = message.lower()
    if code in {"model_not_found", "invalid_model", "model_not_supported"}:
        return True
    if param == "model":
        return True
    return "model" in message and any(
        phrase in message
        for phrase in (
            "not found",
            "does not exist",
            "not available",
            "invalid model",
            "unsupported model",
            "do not have access",
        )
    )


def _http_provider_error(response: requests.Response, api_key: str) -> LLMProviderError:
    status = response.status_code
    error_type, param, provider_code, provider_message = _provider_error_fields(
        response,
        api_key,
    )

    def provider_error(message: str, code: str) -> LLMProviderError:
        return LLMProviderError(
            message,
            code=code,
            provider_status=status,
            provider_error_type=error_type,
            provider_error_param=param,
            provider_error_code=provider_code,
            provider_error_message=provider_message,
        )

    if status == 401:
        return provider_error(
            "The LLM provider rejected AI_LLM_API_KEY.",
            "llm_api_key_rejected",
        )
    if status == 403:
        if _is_model_error(provider_code, param, provider_message or ""):
            return provider_error(
                "AI_LLM_MODEL is not available to the configured provider account.",
                "llm_model_access_denied",
            )
        return provider_error(
            "The LLM provider denied access. Check AI_LLM_API_KEY permissions.",
            "llm_provider_access_denied",
        )
    if _is_model_error(provider_code, param, provider_message or ""):
        return provider_error(
            "The LLM provider rejected AI_LLM_MODEL. Check the model ID and access.",
            "llm_model_rejected",
        )
    if status == 404:
        return provider_error(
            "The LLM provider endpoint returned 404. Check AI_LLM_BASE_URL.",
            "llm_endpoint_not_found",
        )
    if status == 400:
        if (provider_code or "").lower() in {
            "unsupported_parameter",
            "unsupported_value",
        } and (param or "").lower() in {
            "response_format",
            "json_schema",
        }:
            return provider_error(
                "The configured model or provider does not support the required "
                "JSON Schema response format.",
                "llm_structured_output_unsupported",
            )
        return provider_error(
            "The LLM provider rejected the request. Check AI_LLM_MODEL and "
            "structured-output support.",
            "llm_provider_bad_request",
        )
    if status == 429:
        if (provider_code or "").lower() == "insufficient_quota":
            return provider_error(
                "The LLM provider account has insufficient quota or billing.",
                "llm_provider_quota_exceeded",
            )
        return provider_error(
            "The LLM provider rate limit was reached.",
            "llm_provider_rate_limited",
        )
    if status >= 500:
        return provider_error(
            f"The LLM provider returned HTTP {status}.",
            "llm_provider_unavailable",
        )
    return provider_error(
        f"The LLM provider rejected the request (HTTP {status}).",
        "llm_provider_request_failed",
    )


class OpenAICompatibleProvider:
    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str,
        timeout_seconds: int,
    ):
        parsed = urlparse(base_url)
        if (
            parsed.scheme not in {"https", "http"}
            or not parsed.netloc
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or (
                parsed.scheme != "https"
                and parsed.hostname not in {"localhost", "127.0.0.1"}
            )
        ):
            raise ConfigurationError(
                "AI_LLM_BASE_URL must be an HTTPS URL (HTTP is allowed for localhost).",
                code="llm_base_url_invalid",
            )
        if not model:
            raise ConfigurationError(
                "AI_LLM_MODEL must be configured.",
                code="llm_model_missing",
            )
        if not api_key:
            raise ConfigurationError(
                "AI_LLM_API_KEY must be configured.",
                code="llm_api_key_missing",
            )
        self.endpoint = f"{base_url.rstrip('/')}/chat/completions"
        self.model = model
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds

    def create_plan(
        self,
        question: str,
        today: date,
        time_zone: str = "Asia/Manila",
    ) -> dict[str, Any]:
        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": build_system_prompt(today, time_zone),
                },
                {"role": "user", "content": question},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "ai_reporting_plan",
                    "strict": True,
                    "schema": _plan_schema(),
                },
            },
        }
        try:
            response = requests.post(
                self.endpoint,
                json=payload,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
        except requests.RequestException as error:
            if error.response is not None:
                raise _http_provider_error(error.response, self.api_key) from error
            if isinstance(
                error,
                (
                    requests.exceptions.InvalidSchema,
                    requests.exceptions.InvalidURL,
                    requests.exceptions.MissingSchema,
                ),
            ):
                raise LLMProviderError(
                    "AI_LLM_BASE_URL is invalid.",
                    code="llm_base_url_invalid",
                ) from error
            if isinstance(error, requests.Timeout):
                raise LLMProviderError(
                    "Timed out contacting the LLM provider. Check AI_LLM_BASE_URL.",
                    code="llm_provider_timeout",
                ) from error
            if isinstance(error, requests.ConnectionError):
                raise LLMProviderError(
                    "Could not reach the LLM provider. Check AI_LLM_BASE_URL and "
                    "network availability.",
                    code="llm_provider_unreachable",
                ) from error
            raise LLMProviderError(
                "The LLM provider request failed before receiving a response.",
                code="llm_provider_request_failed",
            ) from error

        try:
            response_payload = response.json()
            content = response_payload["choices"][0]["message"]["content"]
            if not isinstance(content, str):
                raise ValueError("The provider returned non-text content.")
            plan = json.loads(content, object_pairs_hook=_reject_duplicate_keys)
        except (ValueError, KeyError, IndexError, TypeError) as error:
            raise LLMProviderError(
                "The LLM provider response did not match the required JSON plan. "
                "Check that AI_LLM_MODEL supports JSON Schema structured outputs.",
                code="llm_invalid_structured_response",
            ) from error
        if not isinstance(plan, dict):
            raise LLMProviderError(
                "The LLM provider response did not match the required JSON plan. "
                "Check that AI_LLM_MODEL supports JSON Schema structured outputs.",
                code="llm_invalid_structured_response",
            )
        return plan


def create_provider(
    settings: AIReportingSettings,
    api_key: str,
) -> QueryPlanProvider:
    if settings.provider != "openai_compatible":
        raise ConfigurationError(
            "AI_LLM_PROVIDER is not supported.",
            code="llm_provider_unsupported",
        )
    if not settings.provider_base_url:
        raise ConfigurationError(
            "AI_LLM_BASE_URL must be configured.",
            code="llm_base_url_missing",
        )
    return OpenAICompatibleProvider(
        base_url=settings.provider_base_url,
        model=settings.model,
        api_key=api_key,
        timeout_seconds=settings.request_timeout_seconds,
    )
