from dataclasses import dataclass

MAX_REPORT_PAGE = 1000


@dataclass(frozen=True)
class QueryLimits:
    max_result_rows: int
    max_date_range_days: int
    max_filters: int = 8
    max_dimensions: int = 3
    max_metrics: int = 3
    max_sort_fields: int = 3
    max_filter_values: int = 20
