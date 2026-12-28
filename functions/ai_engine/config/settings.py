import os
from dataclasses import dataclass

from ai_engine.exceptions.ai_exceptions import ConfigurationError


def _integer_setting(name: str, default: int, minimum: int = 1) -> int:
    value = os.environ.get(name)
    if value is None:
        return default
    try:
        parsed = int(value)
    except ValueError as error:
        raise ConfigurationError(
            f"{name} must be an integer.",
            code=f"{name.lower()}_invalid",
        ) from error
    if parsed < minimum:
        raise ConfigurationError(
            f"{name} must be at least {minimum}.",
            code=f"{name.lower()}_invalid",
        )
    return parsed


def _boolean_setting(
    name: str,
    default: bool,
    secret_value: str | None = None,
) -> bool:
    value = secret_value if secret_value is not None else os.environ.get(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in {"true", "1", "yes"}:
        return True
    if normalized in {"false", "0", "no"}:
        return False
    raise ConfigurationError(
        f"{name} must be true or false.",
        code=f"{name.lower()}_invalid",
    )


@dataclass(frozen=True)
class AIReportingSettings:
    enabled: bool
    provider: str
    provider_base_url: str
    model: str
    request_timeout_seconds: int
    max_request_length: int
    max_result_rows: int
    max_date_range_days: int
    query_timeout_seconds: int
    max_bytes_billed: int
    max_concurrent_requests: int
    max_requests_per_minute: int


def get_settings(
    *,
    enabled_secret: str | None = None,
    provider_secret: str | None = None,
    provider_base_url_secret: str | None = None,
    model_secret: str | None = None,
) -> AIReportingSettings:
    provider = (
        os.environ.get("AI_LLM_PROVIDER", "openai_compatible")
        if provider_secret is None
        else provider_secret
    )
    provider_base_url = (
        os.environ.get("AI_LLM_BASE_URL", "")
        if provider_base_url_secret is None
        else provider_base_url_secret
    )
    model = (
        os.environ.get("AI_LLM_MODEL", "") if model_secret is None else model_secret
    )
    return AIReportingSettings(
        enabled=_boolean_setting(
            "AI_REPORTING_ENABLED",
            False,
            enabled_secret,
        ),
        provider=provider.strip(),
        provider_base_url=provider_base_url.strip(),
        model=model.strip(),
        request_timeout_seconds=_integer_setting("AI_LLM_TIMEOUT_SECONDS", 20),
        max_request_length=_integer_setting("AI_MAX_REQUEST_LENGTH", 1000),
        max_result_rows=_integer_setting("AI_MAX_RESULT_ROWS", 100, minimum=1),
        max_date_range_days=_integer_setting("AI_MAX_DATE_RANGE_DAYS", 366),
        query_timeout_seconds=_integer_setting("AI_QUERY_TIMEOUT_SECONDS", 30),
        max_bytes_billed=_integer_setting("AI_MAX_BYTES_BILLED", 1_000_000_000),
        max_concurrent_requests=_integer_setting("AI_MAX_CONCURRENT_REQUESTS", 4),
        max_requests_per_minute=_integer_setting("AI_MAX_REQUESTS_PER_MINUTE", 10),
    )
