from dataclasses import dataclass
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ai_engine.exceptions.ai_exceptions import InvalidRequestError
from ai_engine.security.query_limits import MAX_REPORT_PAGE


DEFAULT_TIME_ZONE = "Asia/Manila"


@dataclass(frozen=True)
class QueryRequest:
    message: str
    page: int = 1
    time_zone: str = DEFAULT_TIME_ZONE

    @classmethod
    def from_payload(cls, payload: Any, max_length: int) -> "QueryRequest":
        if not isinstance(payload, dict):
            raise InvalidRequestError("The request body must be a JSON object.")
        if "message" not in payload or set(payload) - {
            "message",
            "page",
            "time_zone",
        }:
            raise InvalidRequestError(
                "Only message, optional page, and optional time_zone are accepted."
            )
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
        time_zone = payload.get("time_zone", DEFAULT_TIME_ZONE)
        if not isinstance(time_zone, str) or not time_zone.strip() or len(time_zone) > 64:
            raise InvalidRequestError("time_zone must be a valid IANA time zone.")
        time_zone = time_zone.strip()
        try:
            ZoneInfo(time_zone)
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise InvalidRequestError(
                "time_zone must be a valid IANA time zone."
            ) from error
        return cls(message=message, page=page, time_zone=time_zone)
