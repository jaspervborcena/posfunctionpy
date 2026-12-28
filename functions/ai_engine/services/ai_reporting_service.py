import re
from dataclasses import replace
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from ai_engine.config.settings import AIReportingSettings
from ai_engine.exceptions.ai_exceptions import InvalidPlanError
from ai_engine.llm.provider import QueryPlanProvider
from ai_engine.models.query_plan import DateRange, SortSpec, StoreScope
from ai_engine.models.query_request import QueryRequest
from ai_engine.models.query_response import QueryResponse
from ai_engine.security.permissions import resolve_store_scope
from ai_engine.security.query_limits import QueryLimits
from ai_engine.services.query_executor import BigQueryExecutor
from ai_engine.services.query_validator import validate_planner_output
from ai_engine.services.response_formatter import format_response

_ALL_STATUS_METRICS = (
    "all_status_order_count",
    "all_status_recorded_quantity",
    "all_status_recorded_item_total",
)
_ALL_STATUS_INTENT = re.compile(
    r"\b(?:all|any|every)\s+(?:order\s+)?statuses?\b"
    r"|\ball\s+orders?\s+(?:grouped\s+)?by\s+status\b"
    r"|\bnot\s+(?:only|just)\s+(?:the\s+)?completed\b"
    r"|\bnot\s+(?:completed|complete)\s+only\b",
    re.IGNORECASE,
)
_NON_STATUS_FILTER_INTENT = re.compile(
    r"\b(?:product|products|category|categories|cashier|cashiers|store|stores)\b"
    r"|\bitem\s+code\b",
    re.IGNORECASE,
)
_MONTHS = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}
_MONTH_NAMES_PATTERN = "|".join(
    sorted(_MONTHS, key=len, reverse=True)
)
_MONTH_TOKEN = re.compile(rf"\b(?:{_MONTH_NAMES_PATTERN})\b", re.IGNORECASE)
_MONTH_DATE_RANGE = re.compile(
    rf"\b(?P<month>{_MONTH_NAMES_PATTERN})\.?"
    r"(?:\s+(?P<start_day>\d{1,2})\s*(?:-|[\u2013\u2014]|\bto\b)"
    r"\s*(?P<end_day>\d{1,2}))?,?\s+(?P<year>\d{4})\b",
    re.IGNORECASE,
)


def _requests_all_status_summary(message: str) -> bool:
    normalized = message.casefold()
    if re.search(r"\b(?:except|excluding)\b", normalized):
        return False
    return _ALL_STATUS_INTENT.search(normalized) is not None


def _requested_month_range(message: str) -> DateRange | None:
    if len(_MONTH_TOKEN.findall(message)) != 1:
        return None
    match = _MONTH_DATE_RANGE.search(message)
    if match is None:
        return None
    month = _MONTHS[match.group("month").casefold()]
    year = int(match.group("year"))
    try:
        if match.group("start_day") and match.group("end_day"):
            start_date = date(year, month, int(match.group("start_day")))
            inclusive_end = date(year, month, int(match.group("end_day")))
            if inclusive_end < start_date:
                return None
            end_date = inclusive_end + timedelta(days=1)
        else:
            start_date = date(year, month, 1)
            if month == 12:
                end_date = date(year + 1, 1, 1)
            else:
                end_date = date(year, month + 1, 1)
    except ValueError:
        return None
    return DateRange(start_date=start_date, end_date=end_date)


def _all_status_month_plan(date_range: DateRange, max_result_rows: int) -> dict:
    return {
        "status": "ready",
        "clarification": None,
        "title": "Orders by status",
        "entity": "sales_items",
        "metrics": list(_ALL_STATUS_METRICS),
        "dimensions": ["status"],
        "filters": [],
        "date_range": {
            "start_date": date_range.start_date.isoformat(),
            "end_date": date_range.end_date.isoformat(),
        },
        "sort": [{"field": "all_status_order_count", "direction": "desc"}],
        "limit": min(max_result_rows, 1000),
    }


class AIReportingService:
    def __init__(
        self,
        settings: AIReportingSettings,
        plan_provider: QueryPlanProvider,
        executor: BigQueryExecutor,
    ):
        self.settings = settings
        self.plan_provider = plan_provider
        self.executor = executor

    def run(
        self,
        user_data: dict,
        request: QueryRequest,
        store_scope: StoreScope | None = None,
    ) -> QueryResponse:
        if store_scope is None:
            store_scope = resolve_store_scope(user_data)
        zone = ZoneInfo(request.time_zone)
        today = datetime.now(zone).date()
        requested_month = _requested_month_range(request.message)
        if (
            requested_month is not None
            and _requests_all_status_summary(request.message)
            and _NON_STATUS_FILTER_INTENT.search(request.message) is None
        ):
            raw_plan = _all_status_month_plan(
                requested_month,
                self.settings.max_result_rows,
            )
        else:
            raw_plan = self.plan_provider.create_plan(
                request.message,
                today,
                request.time_zone,
            )
            if (
                requested_month is not None
                and isinstance(raw_plan, dict)
                and raw_plan.get("status") == "ready"
            ):
                raw_plan = {
                    **raw_plan,
                    "date_range": {
                        "start_date": requested_month.start_date.isoformat(),
                        "end_date": requested_month.end_date.isoformat(),
                    },
                }
        planner_result = validate_planner_output(
            raw_plan,
            QueryLimits(
                max_result_rows=min(self.settings.max_result_rows, 1000),
                max_date_range_days=self.settings.max_date_range_days,
            ),
            today,
        )
        if planner_result.status == "clarification":
            return QueryResponse(
                success=False,
                status="clarification_required",
                query=request.message,
                message=planner_result.clarification,
            )

        plan = planner_result.plan
        if plan is None:
            raise InvalidPlanError("A ready planner response must contain a query plan.")
        if _requests_all_status_summary(request.message):
            plan = replace(
                plan,
                metrics=_ALL_STATUS_METRICS,
                dimensions=("status",),
                filters=tuple(
                    filter_spec
                    for filter_spec in plan.filters
                    if filter_spec.field != "status"
                ),
                sort=(SortSpec("all_status_order_count", "desc"),),
            )
        plan = replace(plan, page=request.page)
        rows, total_rows = self.executor.execute(
            plan,
            store_scope,
            self.settings,
            request.time_zone,
        )
        return format_response(
            request.message,
            plan,
            rows,
            total_rows,
            request.time_zone,
        )
