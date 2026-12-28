import unittest
from datetime import date, datetime, timezone
from unittest.mock import patch

from ai_engine.exceptions.ai_exceptions import AccessDeniedError
from ai_engine.exceptions.ai_exceptions import InvalidPlanError
from ai_engine.models.query_plan import (
    DateRange,
    FilterSpec,
    QueryPlan,
    SortSpec,
    StoreScope,
)
from ai_engine.services.query_builder import build_query


def plan():
    return QueryPlan(
        title="Completed sales by product",
        entity="sales_items",
        metrics=("completed_item_total",),
        dimensions=("product_name",),
        filters=(
            FilterSpec("cashier_id", "eq", "' OR 1=1 --"),
        ),
        date_range=DateRange(date(2026, 1, 1), date(2026, 2, 1)),
        sort=(SortSpec("completed_item_total", "desc"),),
        limit=10,
    )


class QueryBuilderTests(unittest.TestCase):
    def test_values_are_parameterized_and_company_store_scope_is_mandatory(self):
        scope = StoreScope(
            store_ids_by_company=(("company-1", ("store-a", "store-b")),)
        )
        with patch(
            "config.get_bigquery_table_name",
            return_value="jasperpos-dev.tovrika_pos_dev.ordersSellingTracking",
        ):
            built = build_query(plan(), scope, "Asia/Manila")

        self.assertIn("FROM `jasperpos-dev.tovrika_pos_dev.ordersSellingTracking`", built.sql)
        self.assertIn("companyId IN UNNEST(@authorized_company_ids)", built.sql)
        self.assertIn("companyId = @authorized_company_0", built.sql)
        self.assertIn("storeId IN UNNEST(@authorized_store_ids_0)", built.sql)
        self.assertNotIn("' OR 1=1 --", built.sql)
        parameter_map = {parameter.name: parameter for parameter in built.parameters}
        self.assertEqual(parameter_map["filter_0"].value, "' OR 1=1 --")
        self.assertEqual(parameter_map["authorized_company_ids"].value, ("company-1",))
        self.assertEqual(parameter_map["result_offset"].value, 0)
        self.assertEqual(
            parameter_map["authorized_store_ids_0"].value,
            ("store-a", "store-b"),
        )
        self.assertIn("LIMIT @result_limit OFFSET @result_offset", built.sql)

    def test_builds_all_status_summary_with_bound_status_filter(self):
        status_plan = QueryPlan(
            **{
                **plan().__dict__,
                "metrics": (
                    "all_status_order_count",
                    "all_status_recorded_quantity",
                    "all_status_recorded_item_total",
                ),
                "dimensions": ("status",),
                "filters": (FilterSpec("status", "eq", "pending"),),
                "sort": (SortSpec("all_status_order_count", "desc"),),
            }
        )
        with patch(
            "config.get_bigquery_table_name",
            return_value="jasperpos-dev.tovrika_pos_dev.ordersSellingTracking",
        ):
            built = build_query(status_plan, StoreScope(all_companies=True), "Asia/Manila")

        self.assertIn("status AS `status`", built.sql)
        self.assertIn(
            "COUNT(DISTINCT invoiceNumber) AS `all_status_order_count`",
            built.sql,
        )
        self.assertIn(
            "SUM(COALESCE(quantity, 0))",
            built.sql,
        )
        self.assertIn("SUM(COALESCE(total, 0))", built.sql)
        self.assertNotIn("status = 'completed'", built.sql)
        self.assertEqual(
            {parameter.name: parameter.value for parameter in built.parameters}[
                "filter_0"
            ],
            "pending",
        )

    def test_uses_local_dates_for_sale_date_and_utc_timestamp_bounds(self):
        local_date_plan = QueryPlan(
            **{
                **plan().__dict__,
                "dimensions": ("sale_date",),
                "date_range": DateRange(date(2026, 12, 28), date(2026, 12, 29)),
            }
        )
        with patch(
            "config.get_bigquery_table_name",
            return_value="jasperpos-dev.tovrika_pos_dev.ordersSellingTracking",
        ):
            built = build_query(
                local_date_plan,
                StoreScope(all_companies=True),
                "Asia/Manila",
            )

        self.assertIn(
            "DATE(createdAt, @time_zone) AS `sale_date`",
            built.sql,
        )
        self.assertIn("createdAt >= @start_timestamp", built.sql)
        self.assertIn("createdAt < @end_timestamp", built.sql)
        parameter_map = {parameter.name: parameter for parameter in built.parameters}
        self.assertEqual(
            parameter_map["start_timestamp"].value,
            datetime(2026, 12, 27, 16, tzinfo=timezone.utc),
        )
        self.assertEqual(
            parameter_map["end_timestamp"].value,
            datetime(2026, 12, 28, 16, tzinfo=timezone.utc),
        )
        self.assertEqual(parameter_map["time_zone"].value, "Asia/Manila")

    def test_admin_scope_is_global_and_independent_of_llm_plan(self):
        with patch(
            "config.get_bigquery_table_name",
            return_value="jasperpos-dev.tovrika_pos_dev.ordersSellingTracking",
        ):
            built = build_query(
                plan(),
                StoreScope(all_companies=True),
                "Asia/Manila",
            )
        self.assertNotIn("companyId IN", built.sql)
        self.assertNotIn("storeId IN", built.sql)
        self.assertFalse(
            any(parameter.name.startswith("authorized_") for parameter in built.parameters)
        )

    def test_page_offset_is_bound_as_a_parameter(self):
        paged_plan = QueryPlan(**{**plan().__dict__, "page": 2})
        with patch(
            "config.get_bigquery_table_name",
            return_value="jasperpos-dev.tovrika_pos_dev.ordersSellingTracking",
        ):
            built = build_query(
                paged_plan,
                StoreScope(all_companies=True),
                "Asia/Manila",
            )
        parameter_map = {parameter.name: parameter for parameter in built.parameters}
        self.assertEqual(parameter_map["result_offset"].value, 10)

    def test_rejects_empty_finite_store_scope(self):
        with self.assertRaises(AccessDeniedError):
            build_query(plan(), StoreScope(), "Asia/Manila")

    def test_rejects_unvalidated_sort_sql_and_limits(self):
        malicious_sort = QueryPlan(
            **{
                **plan().__dict__,
                "sort": (SortSpec("product_name` DESC; DROP TABLE x --", "desc"),),
            }
        )
        excessive_limit = QueryPlan(**{**plan().__dict__, "limit": 1001})
        no_metrics = QueryPlan(**{**plan().__dict__, "metrics": ()})
        with patch(
            "config.get_bigquery_table_name",
            return_value="jasperpos-dev.tovrika_pos_dev.ordersSellingTracking",
        ):
            for query_plan in (malicious_sort, excessive_limit, no_metrics):
                with self.subTest(query_plan=query_plan), self.assertRaises(
                    InvalidPlanError
                ):
                    build_query(
                        query_plan,
                        StoreScope(all_companies=True),
                        "Asia/Manila",
                    )


if __name__ == "__main__":
    unittest.main()
