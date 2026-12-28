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
    def create_plan(self, question: str, today: date) -> dict[str, Any]:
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
) -> tuple[str | None, str | None, str]:
    try:
        payload = response.json()
    except ValueError:
        return None, None, ""
    if not isinstance(payload, dict) or not isinstance(payload.get("error"), dict):
        return None, None, ""

    error = payload["error"]
    code = error.get("code")
    param = error.get("param")
    message = error.get("message")
    return (
        code.strip().lower() if isinstance(code, str) else None,
        param.strip().lower() if isinstance(param, str) else None,
        message.strip().lower() if isinstance(message, str) else "",
    )


def _is_model_error(code: str | None, param: str | None, message: str) -> bool:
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


def _http_provider_error(response: requests.Response) -> LLMProviderError:
    status = response.status_code
    code, param, message = _provider_error_fields(response)
    if status == 401:
        return LLMProviderError(
            "The LLM provider rejected AI_LLM_API_KEY.",
            code="llm_api_key_rejected",
            provider_status=status,
        )
    if status == 403:
        if _is_model_error(code, param, message):
            return LLMProviderError(
                "AI_LLM_MODEL is not available to the configured provider account.",
                code="llm_model_access_denied",
                provider_status=status,
            )
        return LLMProviderError(
            "The LLM provider denied access. Check AI_LLM_API_KEY permissions.",
            code="llm_provider_access_denied",
            provider_status=status,
        )
    if _is_model_error(code, param, message):
        return LLMProviderError(
            "The LLM provider rejected AI_LLM_MODEL. Check the model ID and access.",
            code="llm_model_rejected",
            provider_status=status,
        )
    if status == 404:
        return LLMProviderError(
            "The LLM provider endpoint returned 404. Check AI_LLM_BASE_URL.",
            code="llm_endpoint_not_found",
            provider_status=status,
        )
    if status == 400:
        if code in {"unsupported_parameter", "unsupported_value"} and param in {
            "response_format",
            "json_schema",
        }:
            return LLMProviderError(
                "The configured model or provider does not support the required "
                "JSON Schema response format.",
                code="llm_structured_output_unsupported",
                provider_status=status,
            )
        return LLMProviderError(
            "The LLM provider rejected the request. Check AI_LLM_MODEL and "
            "structured-output support.",
            code="llm_provider_bad_request",
            provider_status=status,
        )
    if status == 429:
        if code == "insufficient_quota":
            return LLMProviderError(
                "The LLM provider account has insufficient quota or billing.",
                code="llm_provider_quota_exceeded",
                provider_status=status,
            )
        return LLMProviderError(
            "The LLM provider rate limit was reached.",
            code="llm_provider_rate_limited",
            provider_status=status,
        )
    if status >= 500:
        return LLMProviderError(
            f"The LLM provider returned HTTP {status}.",
            code="llm_provider_unavailable",
            provider_status=status,
        )
    return LLMProviderError(
        f"The LLM provider rejected the request (HTTP {status}).",
        code="llm_provider_request_failed",
        provider_status=status,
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

    def create_plan(self, question: str, today: date) -> dict[str, Any]:
        payload = {
            "model": self.model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": build_system_prompt(today)},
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
                raise _http_provider_error(error.response) from error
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
