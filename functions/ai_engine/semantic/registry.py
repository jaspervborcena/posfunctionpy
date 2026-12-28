from dataclasses import dataclass


@dataclass(frozen=True)
class FieldDefinition:
    key: str
    column: str
    label: str
    data_type: str


@dataclass(frozen=True)
class MetricDefinition:
    key: str
    expression: str
    label: str
    data_type: str
    description: str


@dataclass(frozen=True)
class EntityDefinition:
    key: str
    table: str
    description: str
    date_column: str
    fields: dict[str, FieldDefinition]
    metrics: dict[str, MetricDefinition]


SALES_ITEM_FIELDS = {
    field.key: field
    for field in (
        FieldDefinition("product_id", "productId", "Product ID", "STRING"),
        FieldDefinition("product_name", "productName", "Product", "STRING"),
        FieldDefinition("item_code", "itemCode", "Item code", "STRING"),
        FieldDefinition("category", "category", "Category", "STRING"),
        FieldDefinition("cashier_id", "cashierId", "Cashier ID", "STRING"),
        FieldDefinition("cashier_name", "cashierName", "Cashier", "STRING"),
        FieldDefinition("store_id", "storeId", "Store ID", "STRING"),
        FieldDefinition(
            "sale_date",
            "DATE(createdAt, @time_zone)",
            "Sale date",
            "DATE",
        ),
    )
}

SALES_ITEM_METRICS = {
    metric.key: metric
    for metric in (
        MetricDefinition(
            "quantity_sold",
            "COALESCE(SUM(IF(status = 'completed', COALESCE(quantity, 0), 0)), 0)",
            "Completed quantity",
            "INT64",
            "Sum of quantity on completed ordersSellingTracking rows.",
        ),
        MetricDefinition(
            "completed_item_total",
            "COALESCE(SUM(IF(status = 'completed', COALESCE(total, 0), 0)), 0)",
            "Completed item total",
            "FLOAT64",
            "Sum of the existing total field on completed item rows. "
            "This is not an adjusted net-revenue calculation.",
        ),
        MetricDefinition(
            "completed_invoice_count",
            "COUNT(DISTINCT IF(status = 'completed', invoiceNumber, NULL))",
            "Completed invoices",
            "INT64",
            "Distinct non-null invoice numbers with completed item rows.",
        ),
    )
}

REPORTING_ENTITIES = {
    "sales_items": EntityDefinition(
        key="sales_items",
        table="ordersSellingTracking",
        description=(
            "Per-item sales tracking rows, including product, category, cashier, "
            "store, status, date, quantity, and recorded total."
        ),
        date_column="createdAt",
        fields=SALES_ITEM_FIELDS,
        metrics=SALES_ITEM_METRICS,
    )
}

FILTERABLE_FIELDS = frozenset(
    {
        "product_id",
        "product_name",
        "item_code",
        "category",
        "cashier_id",
        "cashier_name",
        "store_id",
    }
)
GROUPABLE_FIELDS = frozenset(SALES_ITEM_FIELDS)
SORTABLE_FIELDS = GROUPABLE_FIELDS | frozenset(SALES_ITEM_METRICS)
FILTER_OPERATORS = frozenset({"eq", "in"})
