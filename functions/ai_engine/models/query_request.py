from dataclasses import dataclass
from typing import Any

from ai_engine.exceptions.ai_exceptions import InvalidRequestError
from ai_engine.security.query_limits import MAX_REPORT_PAGE


@dataclass(frozen=True)
class QueryRequest:
    message: str
    page: int = 1

    @classmethod
    def from_payload(cls, payload: Any, max_length: int) -> "QueryRequest":
        if not isinstance(payload, dict):
            raise InvalidRequestError("The request body must be a JSON object.")
        if "message" not in payload or set(payload) - {"message", "page"}:
            raise InvalidRequestError("Only message and optional page are accepted.")
        message = payload.get("message")
        if not isinstance(message, str) or not message.strip():
            raise InvalidRequestError("A non-empty message is required.")
        message = message.strip()
        if len(message) > max_length:
            raise InvalidRequestError(
                f"The message must be at most {max_length} characters."
            )
        page = payload.get("page", 1)
        if (
            isinstance(page, bool)
            or not isinstance(page, int)
            or page < 1
            or page > MAX_REPORT_PAGE
        ):
            raise InvalidRequestError(
                f"page must be an integer between 1 and {MAX_REPORT_PAGE}."
            )
        return cls(message=message, page=page)
