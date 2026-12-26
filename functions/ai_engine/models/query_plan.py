from dataclasses import dataclass
from datetime import date
from typing import Any


@dataclass(frozen=True)
class DateRange:
    start_date: date
    end_date: date


@dataclass(frozen=True)
class FilterSpec:
    field: str
    operator: str
    value: Any


@dataclass(frozen=True)
class SortSpec:
    field: str
    direction: str


@dataclass(frozen=True)
class QueryPlan:
    title: str
    entity: str
    metrics: tuple[str, ...]
    dimensions: tuple[str, ...]
    filters: tuple[FilterSpec, ...]
    date_range: DateRange
    sort: tuple[SortSpec, ...]
    limit: int
    page: int = 1


@dataclass(frozen=True)
class PlannerResult:
    status: str
    clarification: str | None
    plan: QueryPlan | None
    title: str


@dataclass(frozen=True)
class QueryParameter:
    name: str
    value_type: str
    value: Any
    is_array: bool = False


@dataclass(frozen=True)
class BuiltQuery:
    sql: str
    parameters: tuple[QueryParameter, ...]


@dataclass(frozen=True)
class StoreScope:
    all_companies: bool = False
    store_ids_by_company: tuple[tuple[str, tuple[str, ...]], ...] = ()
