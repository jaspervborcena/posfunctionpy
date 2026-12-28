import logging
from typing import Any

from google.auth.exceptions import GoogleAuthError
from google.api_core.exceptions import DeadlineExceeded, GoogleAPICallError
from google.cloud import bigquery

from ai_engine.config.settings import AIReportingSettings
from ai_engine.exceptions.ai_exceptions import (
    QueryExecutionError,
    QueryTimeoutError,
)
from ai_engine.models.query_plan import QueryPlan, StoreScope
from ai_engine.services.query_builder import build_query
from config import get_bigquery_client

logger = logging.getLogger(__name__)


class BigQueryExecutor:
    def execute(
        self,
        plan: QueryPlan,
        store_scope: StoreScope,
        settings: AIReportingSettings,
        time_zone: str,
    ) -> tuple[list[dict[str, Any]], int]:
        built_query = build_query(plan, store_scope, time_zone)
        query_parameters = []
        for parameter in built_query.parameters:
            if parameter.is_array:
                query_parameters.append(
                    bigquery.ArrayQueryParameter(
                        parameter.name,
                        parameter.value_type,
                        list(parameter.value),
                    )
                )
            else:
                query_parameters.append(
                    bigquery.ScalarQueryParameter(
                        parameter.name,
                        parameter.value_type,
                        parameter.value,
                    )
                )

        job_config = bigquery.QueryJobConfig(
            query_parameters=query_parameters,
            maximum_bytes_billed=settings.max_bytes_billed,
            use_query_cache=True,
        )
        try:
            client = get_bigquery_client()
        except GoogleAuthError as error:
            logger.error(
                "AI reporting BigQuery credentials are unavailable (%s).",
                type(error).__name__,
            )
            raise QueryExecutionError("The reporting query could not be completed.") from error
        if client is None:
            raise QueryExecutionError("BigQuery is not available.")

        job = None
        try:
            job = client.query(built_query.sql, job_config=job_config)
            result = job.result(timeout=settings.query_timeout_seconds)
            rows = [dict(row) for row in result]
        except (DeadlineExceeded, TimeoutError) as error:
            logger.warning("AI reporting BigQuery query timed out.")
            if job is not None:
                try:
                    job.cancel()
                except GoogleAPICallError as cancel_error:
                    logger.warning(
                        "AI reporting timed-out query cancellation failed (%s).",
                        type(cancel_error).__name__,
                    )
            raise QueryTimeoutError("The reporting query timed out.") from error
        except (GoogleAPICallError, GoogleAuthError) as error:
            logger.error(
                "AI reporting BigQuery request failed (%s).",
                type(error).__name__,
            )
            raise QueryExecutionError("The reporting query could not be completed.") from error

        total_rows = int(rows[0].get("__ai_total_rows", 0)) if rows else 0
        return [row for row in rows[: plan.limit]], total_rows
