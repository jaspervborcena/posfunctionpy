from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class QueryResponse:
    success: bool
    status: str
    query: str
    report: dict[str, Any] | None = None
    visualization: dict[str, str] | None = None
    applied_filters: list[dict[str, Any]] | None = None
    date_range: dict[str, str] | None = None
    pagination: dict[str, Any] | None = None
    message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "success": self.success,
            "status": self.status,
            "query": self.query,
        }
        for name in (
            "report",
            "visualization",
            "applied_filters",
            "date_range",
            "pagination",
            "message",
        ):
            value = getattr(self, name)
            if value is not None:
                result[name] = value
        return result
