from datetime import datetime
from dataclasses import replace
from zoneinfo import ZoneInfo

from ai_engine.config.settings import AIReportingSettings
from ai_engine.exceptions.ai_exceptions import InvalidPlanError
from ai_engine.llm.provider import QueryPlanProvider
from ai_engine.models.query_plan import StoreScope
from ai_engine.models.query_request import QueryRequest
from ai_engine.models.query_response import QueryResponse
from ai_engine.security.permissions import resolve_store_scope
from ai_engine.security.query_limits import QueryLimits
from ai_engine.services.query_executor import BigQueryExecutor
from ai_engine.services.query_validator import validate_planner_output
from ai_engine.services.response_formatter import format_response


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
        raw_plan = self.plan_provider.create_plan(
            request.message,
            today,
            request.time_zone,
        )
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
