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
                "AI_LLM_BASE_URL must be an HTTPS URL (HTTP is allowed for localhost)."
            )
        if not model:
            raise ConfigurationError("AI_LLM_MODEL must be configured.")
        if not api_key:
            raise ConfigurationError("AI_LLM_API_KEY must be configured.")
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
            status = getattr(getattr(error, "response", None), "status_code", None)
            raise LLMProviderError(
                f"The configured LLM provider request failed (status={status})."
            ) from error

        try:
            response_payload = response.json()
            content = response_payload["choices"][0]["message"]["content"]
            if not isinstance(content, str):
                raise ValueError("The provider returned non-text content.")
            plan = json.loads(content, object_pairs_hook=_reject_duplicate_keys)
        except (ValueError, KeyError, IndexError, TypeError) as error:
            raise LLMProviderError(
                "The configured LLM provider returned an invalid structured response."
            ) from error
        if not isinstance(plan, dict):
            raise LLMProviderError(
                "The configured LLM provider returned an invalid structured response."
            )
        return plan


def create_provider(
    settings: AIReportingSettings,
    api_key: str,
) -> QueryPlanProvider:
    if settings.provider != "openai_compatible":
        raise ConfigurationError("AI_LLM_PROVIDER is not supported.")
    if not settings.provider_base_url:
        raise ConfigurationError("AI_LLM_BASE_URL must be configured.")
    return OpenAICompatibleProvider(
        base_url=settings.provider_base_url,
        model=settings.model,
        api_key=api_key,
        timeout_seconds=settings.request_timeout_seconds,
    )
