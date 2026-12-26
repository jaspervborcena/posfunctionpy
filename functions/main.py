from firebase_admin import initialize_app

# Initialize Firebase Admin SDK once at startup.
initialize_app()

# Only import the functions required for the current deployment.
# Importing the full BigQuery/Firestore trigger graph at startup can exceed the
# Firebase backend bootstrap timeout during deploy discovery.
from paypal_endpoints import paypal_client_config, paypal_create_order, paypal_capture_order
from lalamove_endpoints import get_lalamove_quote
from paymongo_endpoints import paymongo_create_test_qrph, paymongo_get_test_qrph_status
from ai_engine.endpoint import ai_query
from bigquery_triggers import (
    sync_order_to_bigquery,
    sync_order_to_bigquery_update,
    sync_order_selling_tracking_to_bigquery,
    sync_inventory_tracking_to_bigquery,
    sync_order_selling_tracking_update,
    sync_order_selling_tracking_delete,
    sync_order_details_to_bigquery,
    sync_order_details_update,
    sync_order_details_delete,
)
from bigquery_api_endpoints import (
    get_sales_summary_bq,
    get_inventory_summary_bq,
    get_sales_summary_details_bq,
    salesSummaryDetailsProxy,
    get_recon_summary_bq,
    get_recon_invoice_details_bq,
    get_sales_orders_bq,
    get_sales_summary_order_details_bq,
    get_sales_revenue_bq,
    get_sales_adjustments_bq,
    get_sales_customers_bq,
    get_sales_status_breakdown_bq,
)

__all__ = [
    "paypal_client_config",
    "paypal_create_order",
    "paypal_capture_order",
    "get_lalamove_quote",
    "paymongo_create_test_qrph",
    "paymongo_get_test_qrph_status",
    "ai_query",
    "sync_order_to_bigquery",
    "sync_order_to_bigquery_update",
    "sync_order_selling_tracking_to_bigquery",
    "sync_inventory_tracking_to_bigquery",
    "sync_order_selling_tracking_update",
    "sync_order_selling_tracking_delete",
    "sync_order_details_to_bigquery",
    "sync_order_details_update",
    "sync_order_details_delete",
    "get_sales_summary_bq",
    "get_inventory_summary_bq",
    "get_sales_summary_details_bq",
    "salesSummaryDetailsProxy",
    "get_recon_summary_bq",
    "get_recon_invoice_details_bq",
    "get_sales_orders_bq",
    "get_sales_summary_order_details_bq",
    "get_sales_revenue_bq",
    "get_sales_adjustments_bq",
    "get_sales_customers_bq",
    "get_sales_status_breakdown_bq",
]
