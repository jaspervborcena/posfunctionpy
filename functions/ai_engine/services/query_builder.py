import re
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

from ai_engine.exceptions.ai_exceptions import AccessDeniedError, InvalidPlanError
from ai_engine.models.query_plan import (
    BuiltQuery,
    QueryParameter,
    QueryPlan,
    StoreScope,
)
from ai_engine.security.query_limits import MAX_REPORT_PAGE
from ai_engine.semantic.registry import REPORTING_ENTITIES


_TABLE_REFERENCE = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_]+\.[A-Za-z0-9_]+$")


def build_query(
    plan: QueryPlan,
    store_scope: StoreScope,
    time_zone: str,
) -> BuiltQuery:
    entity = REPORTING_ENTITIES.get(plan.entity)
    if entity is None:
        raise InvalidPlanError("The query plan contains an unsupported entity.")
    if not store_scope.all_companies and not store_scope.store_ids_by_company:
        raise AccessDeniedError("No reporting stores are authorized for this user.")
    if (
        isinstance(plan.limit, bool)
        or not isinstance(plan.limit, int)
        or plan.limit < 1
        or plan.limit > 1000
    ):
        raise InvalidPlanError("The query plan contains an invalid result limit.")
    if (
        isinstance(plan.page, bool)
        or not isinstance(plan.page, int)
        or plan.page < 1
        or plan.page > MAX_REPORT_PAGE
    ):
        raise InvalidPlanError("The query plan contains an invalid page number.")
    if not plan.metrics:
        raise InvalidPlanError("The query plan must select at least one metric.")

    from config import get_bigquery_table_name

    table_reference = get_bigquery_table_name(entity.table)
    if not _TABLE_REFERENCE.fullmatch(table_reference):
        raise InvalidPlanError("The configured BigQuery table reference is invalid.")

    select_parts = []
    group_parts = []
    for dimension in plan.dimensions:
        field = entity.fields.get(dimension)
        if field is None:
            raise InvalidPlanError("The query plan contains an unsupported dimension.")
        select_parts.append(f"{field.column} AS `{field.key}`")
        group_parts.append(field.column)

    for metric_key in plan.metrics:
        metric = entity.metrics.get(metric_key)
        if metric is None:
            raise InvalidPlanError("The query plan contains an unsupported metric.")
        select_parts.append(f"{metric.expression} AS `{metric.key}`")

    zone = ZoneInfo(time_zone)
    start_timestamp = datetime.combine(
        plan.date_range.start_date,
        time.min,
        tzinfo=zone,
    ).astimezone(timezone.utc)
    end_timestamp = datetime.combine(
        plan.date_range.end_date,
        time.min,
        tzinfo=zone,
    ).astimezone(timezone.utc)
    parameters = [
        QueryParameter("start_timestamp", "TIMESTAMP", start_timestamp),
        QueryParameter("end_timestamp", "TIMESTAMP", end_timestamp),
    ]
    predicates = [
        f"{entity.date_column} >= @start_timestamp",
        f"{entity.date_column} < @end_timestamp",
    ]
    if "sale_date" in plan.dimensions:
        parameters.append(QueryParameter("time_zone", "STRING", time_zone))
    if not store_scope.all_companies:
        company_ids = tuple(
            sorted({company_id for company_id, _ in store_scope.store_ids_by_company})
        )
        if not company_ids:
            raise AccessDeniedError("No reporting companies are authorized for this user.")
        predicates.append("companyId IN UNNEST(@authorized_company_ids)")
        parameters.append(
            QueryParameter("authorized_company_ids", "STRING", company_ids, is_array=True)
        )

    for index, filter_spec in enumerate(plan.filters):
        field = entity.fields.get(filter_spec.field)
        if field is None:
            raise InvalidPlanError("The query plan contains an unsupported filter field.")
        parameter_name = f"filter_{index}"
        if filter_spec.operator == "eq":
            predicates.append(f"{field.column} = @{parameter_name}")
            parameters.append(QueryParameter(parameter_name, "STRING", filter_spec.value))
        elif filter_spec.operator == "in":
            predicates.append(f"{field.column} IN UNNEST(@{parameter_name})")
            parameters.append(
                QueryParameter(
                    parameter_name,
                    "STRING",
                    tuple(filter_spec.value),
                    is_array=True,
                )
            )
        else:
            raise InvalidPlanError("The query plan contains an unsupported filter operator.")

    if not store_scope.all_companies:
        store_scope_predicates = []
        for index, (company_id, store_ids) in enumerate(
            store_scope.store_ids_by_company
        ):
            if not store_ids:
                raise AccessDeniedError("No reporting stores are authorized for this user.")
            company_parameter = f"authorized_company_{index}"
            store_parameter = f"authorized_store_ids_{index}"
            store_scope_predicates.append(
                f"(companyId = @{company_parameter} "
                f"AND storeId IN UNNEST(@{store_parameter}))"
            )
            parameters.extend(
                (
                    QueryParameter(company_parameter, "STRING", company_id),
                    QueryParameter(store_parameter, "STRING", store_ids, is_array=True),
                )
            )
        predicates.append(f"({' OR '.join(store_scope_predicates)})")

    sql = (
        f"SELECT {', '.join(select_parts)}, COUNT(*) OVER() AS `__ai_total_rows` "
        f"FROM `{table_reference}` "
        f"WHERE {' AND '.join(predicates)}"
    )
    if group_parts:
        sql += f" GROUP BY {', '.join(group_parts)}"

    if plan.sort:
        order_parts = []
        for sort_spec in plan.sort:
            if not isinstance(sort_spec.direction, str) or sort_spec.direction not in {
                "asc",
                "desc",
            }:
                raise InvalidPlanError("The query plan contains an invalid sort direction.")
            if sort_spec.field in plan.dimensions and sort_spec.field in entity.fields:
                alias = entity.fields[sort_spec.field].key
            elif sort_spec.field in plan.metrics and sort_spec.field in entity.metrics:
                alias = entity.metrics[sort_spec.field].key
            else:
                raise InvalidPlanError("The query plan contains an unsupported sort field.")
            order_parts.append(f"`{alias}` {sort_spec.direction.upper()}")
        for dimension in plan.dimensions:
            if dimension not in {item.field for item in plan.sort}:
                order_parts.append(f"`{entity.fields[dimension].key}` ASC")
        sql += f" ORDER BY {', '.join(order_parts)}"
    elif plan.dimensions:
        order_parts = [
            f"`{entity.fields[dimension].key}` ASC"
            for dimension in plan.dimensions
        ]
        sql += f" ORDER BY {', '.join(order_parts)}"

    sql += " LIMIT @result_limit OFFSET @result_offset"
    parameters.append(QueryParameter("result_limit", "INT64", plan.limit + 1))
    parameters.append(
        QueryParameter("result_offset", "INT64", (plan.page - 1) * plan.limit)
    )
    return BuiltQuery(sql=sql, parameters=tuple(parameters))
