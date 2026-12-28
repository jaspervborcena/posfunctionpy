class AIReportingError(Exception):
    """Base class for expected AI reporting failures."""


class ConfigurationError(AIReportingError):
    """AI reporting configuration is missing or invalid."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "ai_reporting_configuration_error",
    ):
        super().__init__(message)
        self.code = code


class InvalidRequestError(AIReportingError):
    """The incoming reporting request is invalid."""


class AccessDeniedError(AIReportingError):
    """The authenticated user is not authorized to run AI reports."""


class InvalidPlanError(AIReportingError):
    """The generated query plan is malformed or unsupported."""


class LLMProviderError(AIReportingError):
    """The configured LLM provider failed or returned invalid output."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "llm_provider_error",
        provider_status: int | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.provider_status = provider_status


class QueryExecutionError(AIReportingError):
    """The approved BigQuery query failed."""


class QueryTimeoutError(QueryExecutionError):
    """The approved BigQuery query exceeded its time limit."""
