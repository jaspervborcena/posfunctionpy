from datetime import date, datetime
from decimal import Decimal
import math
from typing import Any

from ai_engine.models.query_plan import QueryPlan
from ai_engine.models.query_response import QueryResponse
from ai_engine.semantic.registry import REPORTING_ENTITIES


def _json_safe(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def _visualization(plan: QueryPlan) -> str:
    if not plan.dimensions:
        return "summary_cards"
    if "sale_date" in plan.dimensions:
        return "line"
    if len(plan.dimensions) == 1:
        return "bar"
    return "table"


def format_response(
    question: str,
    plan: QueryPlan,
    rows: list[dict[str, Any]],
    total_rows: int,
    time_zone: str,
) -> QueryResponse:
    entity = REPORTING_ENTITIES[plan.entity]
    columns = []
    for key in plan.dimensions:
        field = entity.fields[key]
        columns.append(
            {
                "key": field.key,
                "label": field.label,
                "data_type": field.data_type,
                "kind": "dimension",
            }
        )
    for key in plan.metrics:
        metric = entity.metrics[key]
        columns.append(
            {
                "key": metric.key,
                "label": metric.label,
                "data_type": metric.data_type,
                "description": metric.description,
                "kind": "metric",
            }
        )

    clean_rows = [
        {
            key: _json_safe(value)
            for key, value in row.items()
            if key != "__ai_total_rows"
        }
        for row in rows
    ]
    filters = [
        {
            "field": filter_spec.field,
            "operator": filter_spec.operator,
            "value": _json_safe(filter_spec.value),
        }
        for filter_spec in plan.filters
    ]
    return QueryResponse(
        success=True,
        status="success",
        query=question,
        report={
            "title": plan.title,
            "columns": columns,
            "rows": clean_rows,
            "total_rows": total_rows,
        },
        visualization={"type": _visualization(plan)},
        applied_filters=filters,
        date_range={
            "start_date": plan.date_range.start_date.isoformat(),
            "end_date_exclusive": plan.date_range.end_date.isoformat(),
            "time_zone": time_zone,
        },
        pagination={
            "page": plan.page,
            "limit": plan.limit,
            "returned_rows": len(clean_rows),
            "total_pages": math.ceil(total_rows / plan.limit) if total_rows else 0,
            "has_previous": plan.page > 1 and total_rows > 0,
            "has_more": plan.page * plan.limit < total_rows,
        },
    )
