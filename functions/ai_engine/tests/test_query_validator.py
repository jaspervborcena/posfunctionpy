import unittest
from datetime import date

from ai_engine.exceptions.ai_exceptions import InvalidPlanError, InvalidRequestError
from ai_engine.models.query_request import QueryRequest
from ai_engine.security.query_limits import QueryLimits
from ai_engine.services.query_validator import validate_planner_output


def valid_plan():
    return {
        "status": "ready",
        "clarification": None,
        "title": "Completed quantity by product",
        "entity": "sales_items",
        "metrics": ["quantity_sold"],
        "dimensions": ["product_name"],
        "filters": [],
        "date_range": {"start_date": "2026-01-01", "end_date": "2026-02-01"},
        "sort": [{"field": "quantity_sold", "direction": "desc"}],
        "limit": 10,
    }


class QueryValidatorTests(unittest.TestCase):
    def setUp(self):
        self.limits = QueryLimits(max_result_rows=100, max_date_range_days=366)
        self.today = date(2026, 2, 12)

    def test_accepts_supported_plan(self):
        result = validate_planner_output(valid_plan(), self.limits, self.today)
        self.assertEqual(result.status, "ready")
        self.assertEqual(result.plan.metrics, ("quantity_sold",))

    def test_accepts_status_summary_for_any_status(self):
        plan = valid_plan()
        plan["metrics"] = [
            "all_status_order_count",
            "all_status_recorded_quantity",
            "all_status_recorded_item_total",
        ]
        plan["dimensions"] = ["status"]
        plan["filters"] = [
            {"field": "status", "operator": "eq", "value": "pending"}
        ]
        plan["sort"] = [{"field": "all_status_order_count", "direction": "desc"}]

        result = validate_planner_output(plan, self.limits, self.today)

        self.assertEqual(result.plan.dimensions, ("status",))
        self.assertEqual(result.plan.filters[0].value, "pending")
        self.assertEqual(result.plan.metrics, tuple(plan["metrics"]))

    def test_accepts_current_month_range_with_tomorrow_as_exclusive_end(self):
        plan = valid_plan()
        plan["date_range"] = {
            "start_date": "2026-02-01",
            "end_date": "2026-02-13",
        }
        result = validate_planner_output(plan, self.limits, self.today)
        self.assertEqual(result.plan.date_range.end_date.isoformat(), "2026-02-13")

    def test_rejects_unknown_entity_field_and_operator(self):
        for mutate in (
            lambda value: value.update(entity="orders; DROP TABLE orders"),
            lambda value: value.update(dimensions=["customer_email"]),
            lambda value: value.update(
                filters=[{"field": "cashier_id", "operator": "like", "value": "%"}]
            ),
        ):
            plan = valid_plan()
            mutate(plan)
            with self.subTest(plan=plan), self.assertRaises(InvalidPlanError):
                validate_planner_output(plan, self.limits, self.today)

    def test_rejects_excessive_limit_and_date_range(self):
        over_limit = valid_plan()
        over_limit["limit"] = 101
        over_range = valid_plan()
        over_range["date_range"] = {
            "start_date": "2025-01-01",
            "end_date": "2026-02-01",
        }
        for plan in (over_limit, over_range):
            with self.subTest(plan=plan), self.assertRaises(InvalidPlanError):
                validate_planner_output(plan, self.limits, self.today)

    def test_malformed_llm_response_and_prompt_injection_plan_are_rejected(self):
        invalid_structure = valid_plan()
        invalid_structure["sql"] = "SELECT * FROM users"
        injected_entity = valid_plan()
        injected_entity["entity"] = "sales_items WHERE 1=1"
        for plan in (invalid_structure, injected_entity):
            with self.subTest(plan=plan), self.assertRaises(InvalidPlanError):
                validate_planner_output(plan, self.limits, self.today)

    def test_returns_structured_clarification(self):
        clarification = {
            **valid_plan(),
            "status": "clarification",
            "clarification": "Which supported metric should be used?",
        }
        result = validate_planner_output(clarification, self.limits, self.today)
        self.assertEqual(result.status, "clarification")
        self.assertIsNone(result.plan)

    def test_missing_date_range_returns_clarification(self):
        plan = valid_plan()
        plan["date_range"] = None
        result = validate_planner_output(plan, self.limits, self.today)
        self.assertEqual(result.status, "clarification")
        self.assertEqual(result.clarification, "What date range should I use?")

    def test_request_rejects_client_supplied_scope_and_oversized_text(self):
        with self.assertRaises(InvalidRequestError):
            QueryRequest.from_payload(
                {"message": "show sales", "storeId": "another-store"},
                max_length=100,
            )
        with self.assertRaises(InvalidRequestError):
            QueryRequest.from_payload({"message": "x" * 101}, max_length=100)
        with self.assertRaises(InvalidRequestError):
            QueryRequest.from_payload({"message": "show sales", "page": 0}, 100)
        self.assertEqual(
            QueryRequest.from_payload(
                {"message": "show sales", "page": 2},
                100,
            ).page,
            2,
        )


if __name__ == "__main__":
    unittest.main()
