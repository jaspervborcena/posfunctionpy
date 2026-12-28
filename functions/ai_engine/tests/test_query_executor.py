import unittest
from datetime import date
from unittest.mock import MagicMock, patch

from google.api_core.exceptions import DeadlineExceeded

from ai_engine.config.settings import AIReportingSettings
from ai_engine.exceptions.ai_exceptions import QueryTimeoutError
from ai_engine.models.query_plan import (
    BuiltQuery,
    DateRange,
    QueryPlan,
    StoreScope,
)
from ai_engine.services.query_executor import BigQueryExecutor


class QueryExecutorTests(unittest.TestCase):
    def test_bigquery_timeout_is_reported_as_query_timeout(self):
        plan = QueryPlan(
            title="Completed quantity",
            entity="sales_items",
            metrics=("quantity_sold",),
            dimensions=(),
            filters=(),
            date_range=DateRange(date(2026, 1, 1), date(2026, 2, 1)),
            sort=(),
            limit=10,
        )
        settings = AIReportingSettings(
            enabled=True,
            provider="openai_compatible",
            provider_base_url="https://llm.example/v1",
            model="test",
            request_timeout_seconds=20,
            max_request_length=1000,
            max_result_rows=100,
            max_date_range_days=366,
            query_timeout_seconds=2,
            max_bytes_billed=1_000_000_000,
            max_concurrent_requests=4,
            max_requests_per_minute=10,
        )
        client = MagicMock()
        client.query.return_value.result.side_effect = DeadlineExceeded("timeout")

        with (
            patch(
                "ai_engine.services.query_executor.build_query",
                return_value=BuiltQuery("SELECT 1", ()),
            ),
            patch(
                "ai_engine.services.query_executor.get_bigquery_client",
                return_value=client,
            ),
            self.assertRaises(QueryTimeoutError),
        ):
            BigQueryExecutor().execute(
                plan,
                StoreScope(all_companies=True),
                settings,
                "Asia/Manila",
            )

        client.query.return_value.result.assert_called_once_with(timeout=2)
        client.query.return_value.cancel.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
