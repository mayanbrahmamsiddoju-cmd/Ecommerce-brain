"""Versioned sales calculations for an explicitly selected, validated cohort.

This module does not fetch records or establish source coverage. Callers must
select a single provenance scope, validate source relationships, and prove
coverage before using the result as a business metric.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from uuid import UUID

METRIC_VERSION = "sales-v1"
_MONEY_QUANTUM = Decimal("0.01")


class RecordOrigin(StrEnum):
    HISTORICAL = "HISTORICAL"
    SIMULATED = "SIMULATED"


class DataMode(StrEnum):
    HISTORICAL = "HISTORICAL"
    SIMULATED = "SIMULATED"
    COMBINED = "COMBINED"


@dataclass(frozen=True, slots=True)
class MetricScope:
    """Identifies one source or one simulation; never a blended population."""

    origin: RecordOrigin
    currency: str
    dataset_version_id: UUID | None = None
    simulation_run_id: UUID | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.origin, RecordOrigin):
            raise TypeError("Invalid record origin")
        if (
            len(self.currency) != 3
            or not self.currency.isascii()
            or not self.currency.isalpha()
            or not self.currency.isupper()
        ):
            raise ValueError("Currency must be an uppercase ISO currency code")
        if self.origin == RecordOrigin.HISTORICAL:
            if self.dataset_version_id is None or self.simulation_run_id is not None:
                raise ValueError("Historical scope requires a dataset version only")
        else:
            if self.simulation_run_id is None or self.dataset_version_id is not None:
                raise ValueError("Simulated scope requires a simulation run only")
            if self.currency != "INR":
                raise ValueError("Simulated Indian business records must use INR")


def validate_mode_scope(
    mode: DataMode, scope: MetricScope, run_id: UUID | None
) -> None:
    """Reject an origin or simulation run outside the requested investigation."""
    if not isinstance(mode, DataMode):
        raise TypeError("Invalid data mode")
    if mode == DataMode.HISTORICAL and run_id is not None:
        raise ValueError("Historical mode cannot select a simulation run")
    if mode == DataMode.SIMULATED and run_id is None:
        raise ValueError("Simulated mode requires a simulation run")
    if scope.origin == RecordOrigin.HISTORICAL:
        if mode == DataMode.SIMULATED:
            raise ValueError("Historical records are not allowed in simulated mode")
    else:
        if (
            mode == DataMode.HISTORICAL
            or run_id is None
            or scope.simulation_run_id != run_id
        ):
            raise ValueError("Simulation scope does not match the requested run")


@dataclass(frozen=True, slots=True)
class SalesItem:
    """A single source item amount excluding freight, not a payment total."""

    item_id: UUID
    order_id: UUID
    scope: MetricScope
    amount: Decimal

    def __post_init__(self) -> None:
        if (
            not isinstance(self.amount, Decimal)
            or not self.amount.is_finite()
            or self.amount < 0
        ):
            raise ValueError("Item amount must be a non-negative finite Decimal")


@dataclass(frozen=True, slots=True)
class SalesOrder:
    order_id: UUID
    scope: MetricScope
    placed_at: datetime
    status: str
    items: tuple[SalesItem, ...]

    def __post_init__(self) -> None:
        if self.placed_at.tzinfo is None or self.placed_at.utcoffset() is None:
            raise ValueError("Order time must be timezone-aware")
        if not self.status or not self.status.strip():
            raise ValueError("Order status is required")
        if any(
            item.order_id != self.order_id or item.scope != self.scope
            for item in self.items
        ):
            raise ValueError("Order items must belong to the same order and scope")


@dataclass(frozen=True, slots=True)
class SalesPolicy:
    """Versioned source-specific status rules; no statuses are inferred."""

    version: str
    eligible_statuses: frozenset[str]
    cancelled_statuses: frozenset[str]
    other_statuses: frozenset[str]

    def __post_init__(self) -> None:
        groups = (self.eligible_statuses, self.cancelled_statuses, self.other_statuses)
        if (
            not self.version.strip()
            or not self.eligible_statuses
            or not self.cancelled_statuses
        ):
            raise ValueError("Version and eligible/cancelled statuses are required")
        if any(not isinstance(group, frozenset) for group in groups):
            raise ValueError("Status groups must be immutable")
        if any(
            not isinstance(status, str) or not status.strip()
            for group in groups
            for status in group
        ):
            raise ValueError("Status values must be nonempty strings")
        if (
            self.eligible_statuses & self.cancelled_statuses
            or self.eligible_statuses & self.other_statuses
            or self.cancelled_statuses & self.other_statuses
        ):
            raise ValueError("Status groups must not overlap")


@dataclass(frozen=True, slots=True)
class SalesSummary:
    metric_version: str
    policy_version: str
    scope: MetricScope
    start: datetime
    end: datetime
    gmv: Decimal
    eligible_order_count: int
    average_order_value: Decimal | None
    cancelled_order_count: int
    cohort_order_count: int
    cancellation_rate: Decimal | None
    coverage_start: datetime | None = None
    coverage_end: datetime | None = None
    coverage_evidence: str | None = None
    source_timezone: str | None = None
    source_timezone_evidence: str | None = None


def summarize_sales(
    orders: tuple[SalesOrder, ...],
    *,
    scope: MetricScope,
    start: datetime,
    end: datetime,
    policy: SalesPolicy,
    coverage_confirmed: bool,
) -> SalesSummary:
    """Calculate GMV, AOV and cancellation rate for a covered [start, end) cohort.

    GMV is the sum of item amounts, excluding freight. An absent eligible item,
    unclassified status, duplicate identity or mixed scope is rejected rather
    than silently producing a misleading metric. Empty covered cohorts have
    zero GMV/count and undefined ratios. Coverage must be independently checked.
    """
    if coverage_confirmed is not True:
        raise ValueError("Source coverage must be confirmed before calculating metrics")
    if (
        start.tzinfo is None
        or start.utcoffset() is None
        or end.tzinfo is None
        or end.utcoffset() is None
        or start >= end
    ):
        raise ValueError("Period must be an increasing timezone-aware interval")
    statuses = (
        policy.eligible_statuses | policy.cancelled_statuses | policy.other_statuses
    )
    seen_orders: set[UUID] = set()
    seen_items: set[UUID] = set()
    gmv = Decimal(0)
    eligible = cancelled = total = 0
    for order in orders:
        if order.scope != scope:
            raise ValueError("Cannot aggregate different sources, runs, or currencies")
        if order.order_id in seen_orders:
            raise ValueError("Duplicate order in cohort")
        seen_orders.add(order.order_id)
        if not start <= order.placed_at < end:
            raise ValueError("Order lies outside the requested period")
        if order.status not in statuses:
            raise ValueError("Unclassified order status")
        for item in order.items:
            if item.item_id in seen_items:
                raise ValueError("Duplicate order item in cohort")
            seen_items.add(item.item_id)
        total += 1
        if order.status in policy.cancelled_statuses:
            cancelled += 1
        elif order.status in policy.eligible_statuses:
            if not order.items:
                raise ValueError("Eligible order has no validated items")
            eligible += 1
            gmv += sum((item.amount for item in order.items), Decimal(0))
    aov = (
        (gmv / eligible).quantize(_MONEY_QUANTUM, rounding=ROUND_HALF_UP)
        if eligible
        else None
    )
    rate = Decimal(cancelled) / Decimal(total) if total else None
    return SalesSummary(
        METRIC_VERSION,
        policy.version,
        scope,
        start,
        end,
        gmv,
        eligible,
        aov,
        cancelled,
        total,
        rate,
    )
