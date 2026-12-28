import unittest
from datetime import date, datetime, timezone
from unittest.mock import MagicMock
from unittest.mock import patch

from ai_engine.config.settings import AIReportingSettings
from ai_engine.exceptions.ai_exceptions import AccessDeniedError
from ai_engine.models.query_request import QueryRequest
from ai_engine.services.ai_reporting_service import AIReportingService


def settings():
    return AIReportingSettings(
        enabled=True,
        provider="openai_compatible",
        provider_base_url="https://llm.example/v1",
        model="report-model",
        request_timeout_seconds=20,
        max_request_length=1000,
        max_result_rows=100,
        max_date_range_days=366,
        query_timeout_seconds=30,
        max_bytes_billed=1_000_000_000,
        max_concurrent_requests=4,
        max_requests_per_minute=10,
    )


def user():
    return {
        "auth_email": "admin@example.com",
        "auth_email_verified": True,
        "email": "admin@example.com",
        "permissions": {"companyId": "company-1", "roleId": "admin"},
    }


def ready_plan():
    return {
        "status": "ready",
        "clarification": None,
        "title": "Completed sales by product",
        "entity": "sales_items",
        "metrics": ["completed_item_total"],
        "dimensions": ["product_name"],
        "filters": [],
        "date_range": {"start_date": "2026-01-01", "end_date": "2026-02-01"},
        "sort": [{"field": "completed_item_total", "direction": "desc"}],
        "limit": 10,
    }


class AIReportingServiceTests(unittest.TestCase):
    def test_uses_local_date_for_planning_and_returns_timezone(self):
        provider = MagicMock()
        provider.create_plan.return_value = ready_plan()
        executor = MagicMock()
        executor.execute.return_value = ([], 0)

        class FixedDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                utc_now = datetime(2026, 12, 27, 20, tzinfo=timezone.utc)
                return utc_now.astimezone(tz) if tz else utc_now

        with patch("ai_engine.services.ai_reporting_service.datetime", FixedDateTime):
            response = AIReportingService(settings(), provider, executor).run(
                user(),
                QueryRequest("show completed sales by product", time_zone="Asia/Manila"),
            ).to_dict()

        provider.create_plan.assert_called_once_with(
            "show completed sales by product",
            date(2026, 12, 28),
            "Asia/Manila",
        )
        self.assertEqual(executor.execute.call_args.args[-1], "Asia/Manila")
        self.assertEqual(response["date_range"]["time_zone"], "Asia/Manila")

    def test_formats_empty_results_for_angular(self):
        provider = MagicMock()
        provider.create_plan.return_value = ready_plan()
        executor = MagicMock()
        executor.execute.return_value = ([], 0)

        response = AIReportingService(settings(), provider, executor).run(
            user(),
            QueryRequest("show completed sales by product",),
        ).to_dict()

        self.assertTrue(response["success"])
        self.assertEqual(response["report"]["rows"], [])
        self.assertEqual(response["report"]["total_rows"], 0)
        self.assertEqual(response["visualization"]["type"], "bar")
        self.assertFalse(response["pagination"]["has_more"])
        provider.create_plan.assert_called_once()

    def test_unsupported_question_returns_clarification(self):
        provider = MagicMock()
        provider.create_plan.return_value = {
            **ready_plan(),
            "status": "clarification",
            "clarification": "Which completed sales metric do you want?",
        }
        executor = MagicMock()
        response = AIReportingService(settings(), provider, executor).run(
            user(),
            QueryRequest("show customer names",),
        ).to_dict()

        self.assertFalse(response["success"])
        self.assertEqual(response["status"], "clarification_required")
        self.assertEqual(
            response["message"],
            "Which completed sales metric do you want?",
        )
        executor.execute.assert_not_called()

    def test_denied_user_does_not_call_planner_or_executor(self):
        provider = MagicMock()
        executor = MagicMock()
        denied_user = {
            **user(),
            "permissions": {
                "companyId": "company-1",
                "storeId": "store-1",
                "roleId": "cashier",
            },
        }
        with self.assertRaises(AccessDeniedError):
            AIReportingService(settings(), provider, executor).run(
                denied_user,
                QueryRequest("show sales"),
            )
        provider.create_plan.assert_not_called()
        executor.execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
