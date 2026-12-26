from datetime import date
from typing import Any

from ai_engine.exceptions.ai_exceptions import InvalidPlanError
from ai_engine.models.query_plan import (
    DateRange,
    FilterSpec,
    PlannerResult,
    QueryPlan,
    SortSpec,
)
from ai_engine.security.query_limits import QueryLimits
from ai_engine.semantic.registry import (
    FILTERABLE_FIELDS,
    FILTER_OPERATORS,
    GROUPABLE_FIELDS,
    REPORTING_ENTITIES,
    SORTABLE_FIELDS,
)

PLAN_KEYS = {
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
}


def _string_list(
    value: Any,
    name: str,
    maximum: int,
    *,
    allow_empty: bool = True,
) -> list[str]:
    if not isinstance(value, list) or len(value) > maximum:
        raise InvalidPlanError(f"{name} must be a list with at most {maximum} values.")
    if not allow_empty and not value:
        raise InvalidPlanError(f"At least one {name} value is required.")
    if any(not isinstance(item, str) for item in value):
        raise InvalidPlanError(f"Every {name} value must be a string.")
    if len(set(value)) != len(value):
        raise InvalidPlanError(f"{name} values must be unique.")
    return value


def _parse_date(value: Any, name: str) -> date:
    if not isinstance(value, str):
        raise InvalidPlanError(f"{name} must be an ISO date.")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise InvalidPlanError(f"{name} must be an ISO date.") from error
    if parsed.isoformat() != value:
        raise InvalidPlanError(f"{name} must use YYYY-MM-DD format.")
    return parsed


def _parse_date_range(value: Any, limits: QueryLimits, today: date) -> DateRange:
    if not isinstance(value, dict) or set(value) != {"start_date", "end_date"}:
        raise InvalidPlanError("date_range must contain start_date and end_date.")
    start_date = _parse_date(value.get("start_date"), "date_range.start_date")
    end_date = _parse_date(value.get("end_date"), "date_range.end_date")
    span = (end_date - start_date).days
    if span <= 0:
        raise InvalidPlanError("date_range.end_date must be later than start_date.")
    if span > limits.max_date_range_days:
        raise InvalidPlanError(
            f"The requested date range exceeds {limits.max_date_range_days} days."
        )
    if end_date > date.fromordinal(today.toordinal() + 1):
        raise InvalidPlanError("date_range.end_date cannot be in the future.")
    return DateRange(start_date=start_date, end_date=end_date)


def validate_planner_output(
    output: Any,
    limits: QueryLimits,
    today: date,
) -> PlannerResult:
    if not isinstance(output, dict) or set(output) != PLAN_KEYS:
        raise InvalidPlanError("The generated query plan has an invalid structure.")

    status = output.get("status")
    title = output.get("title")
    clarification = output.get("clarification")
    if not isinstance(status, str) or status not in {"ready", "clarification"}:
        raise InvalidPlanError("The generated query plan has an invalid status.")
    if not isinstance(title, str) or not title.strip() or len(title.strip()) > 80:
        raise InvalidPlanError("The report title must contain 1 to 80 characters.")
    title = title.strip()
    if "<" in title or ">" in title:
        raise InvalidPlanError("The report title cannot contain markup.")

    if status == "clarification":
        if not isinstance(clarification, str) or not clarification.strip():
            raise InvalidPlanError("A clarification message is required.")
        if len(clarification.strip()) > 300:
            raise InvalidPlanError("The clarification message is too long.")
        return PlannerResult(
            status=status,
            clarification=clarification.strip(),
            plan=None,
            title=title,
        )
    if clarification is not None:
        raise InvalidPlanError("A ready query plan cannot include a clarification.")

    entity_key = output.get("entity")
    entity = REPORTING_ENTITIES.get(entity_key) if isinstance(entity_key, str) else None
    if entity is None:
        raise InvalidPlanError("The requested reporting entity is not supported.")
    if output.get("date_range") is None:
        return PlannerResult(
            status="clarification",
            clarification="What date range should I use?",
            plan=None,
            title=title,
        )

    metric_keys = _string_list(
        output.get("metrics"),
        "metrics",
        limits.max_metrics,
        allow_empty=False,
    )
    if any(key not in entity.metrics for key in metric_keys):
        raise InvalidPlanError("The query plan contains an unsupported metric.")

    dimensions = _string_list(
        output.get("dimensions"),
        "dimensions",
        limits.max_dimensions,
    )
    if any(key not in GROUPABLE_FIELDS or key not in entity.fields for key in dimensions):
        raise InvalidPlanError("The query plan contains an unsupported dimension.")

    raw_filters = output.get("filters")
    if not isinstance(raw_filters, list) or len(raw_filters) > limits.max_filters:
        raise InvalidPlanError(
            f"filters must be a list with at most {limits.max_filters} values."
        )
    filters = []
    for item in raw_filters:
        if not isinstance(item, dict) or set(item) != {"field", "operator", "value"}:
            raise InvalidPlanError("Every filter must contain field, operator, and value.")
        field = item["field"]
        operator = item["operator"]
        value = item["value"]
        if (
            not isinstance(field, str)
            or field not in FILTERABLE_FIELDS
            or field not in entity.fields
        ):
            raise InvalidPlanError("The query plan contains an unsupported filter field.")
        if not isinstance(operator, str) or operator not in FILTER_OPERATORS:
            raise InvalidPlanError("The query plan contains an unsupported filter operator.")
        if operator == "eq":
            if not isinstance(value, str) or len(value) > 256:
                raise InvalidPlanError("Filter values must be strings of at most 256 characters.")
        elif (
            not isinstance(value, list)
            or not value
            or len(value) > limits.max_filter_values
            or any(not isinstance(entry, str) or len(entry) > 256 for entry in value)
        ):
            raise InvalidPlanError(
                f"'in' filters require 1 to {limits.max_filter_values} string values."
            )
        filters.append(FilterSpec(field=field, operator=operator, value=value))

    date_range = _parse_date_range(
        output.get("date_range"),
        limits,
        today,
    )

    raw_sort = output.get("sort")
    if not isinstance(raw_sort, list) or len(raw_sort) > limits.max_sort_fields:
        raise InvalidPlanError(
            f"sort must be a list with at most {limits.max_sort_fields} values."
        )
    sort = []
    for item in raw_sort:
        if not isinstance(item, dict) or set(item) != {"field", "direction"}:
            raise InvalidPlanError("Every sort entry must contain field and direction.")
        field = item["field"]
        direction = item["direction"]
        if not isinstance(field, str) or field not in SORTABLE_FIELDS:
            raise InvalidPlanError("The query plan contains an unsupported sort field.")
        if field not in dimensions and field not in metric_keys:
            raise InvalidPlanError("Sort fields must be selected dimensions or metrics.")
        if not isinstance(direction, str) or direction not in {"asc", "desc"}:
            raise InvalidPlanError("Sort direction must be asc or desc.")
        sort.append(SortSpec(field=field, direction=direction))

    limit = output.get("limit")
    if (
        isinstance(limit, bool)
        or not isinstance(limit, int)
        or limit < 1
        or limit > limits.max_result_rows
    ):
        raise InvalidPlanError(
            f"limit must be between 1 and {limits.max_result_rows}."
        )

    return PlannerResult(
        status=status,
        clarification=None,
        plan=QueryPlan(
            title=title,
            entity=entity_key,
            metrics=tuple(metric_keys),
            dimensions=tuple(dimensions),
            filters=tuple(filters),
            date_range=date_range,
            sort=tuple(sort),
            limit=limit,
        ),
        title=title,
    )
