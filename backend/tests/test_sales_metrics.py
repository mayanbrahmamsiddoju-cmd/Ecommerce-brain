from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from app.business.metrics.sales import (
    DataMode,
    MetricScope,
    RecordOrigin,
    SalesItem,
    SalesOrder,
    SalesPolicy,
    summarize_sales,
    validate_mode_scope,
)

START = datetime(2025, 1, 1, tzinfo=UTC)
END = datetime(2025, 1, 2, tzinfo=UTC)
POLICY = SalesPolicy(
    "fixture-v1",
    frozenset({"delivered"}),
    frozenset({"cancelled"}),
    frozenset({"pending"}),
)


def order(scope, status, amounts, placed_at=START):
    order_id = uuid4()
    items = tuple(
        SalesItem(uuid4(), order_id, scope, Decimal(amount)) for amount in amounts
    )
    return SalesOrder(order_id, scope, placed_at, status, items)


def summary(orders, scope, **kwargs):
    return summarize_sales(
        tuple(orders),
        scope=scope,
        start=START,
        end=END,
        policy=POLICY,
        coverage_confirmed=kwargs.get("coverage_confirmed", True),
    )


def test_independently_calculated_cohort_metrics():
    scope = MetricScope(RecordOrigin.HISTORICAL, "BRL", dataset_version_id=uuid4())
    orders = [
        order(scope, "delivered", ["10.10", "5.20"]),
        order(scope, "delivered", ["9.70"]),
        order(scope, "cancelled", ["100.00"]),
        order(scope, "pending", []),
    ]
    result = summary(orders, scope)
    assert result.gmv == Decimal("25.00")
    assert result.eligible_order_count == 2
    assert result.average_order_value == Decimal("12.50")
    assert result.cancelled_order_count == 1
    assert result.cohort_order_count == 4
    assert result.cancellation_rate == Decimal("0.25")
    assert result.scope.currency == "BRL"


def test_missing_coverage_and_zero_denominators():
    scope = MetricScope(RecordOrigin.HISTORICAL, "BRL", dataset_version_id=uuid4())
    with pytest.raises(ValueError, match="coverage"):
        summary([], scope, coverage_confirmed=False)
    result = summary([], scope)
    assert result.gmv == Decimal(0)
    assert result.average_order_value is None
    assert result.cancellation_rate is None


def test_mixed_currency_source_and_run_are_rejected():
    source = uuid4()
    historical = MetricScope(RecordOrigin.HISTORICAL, "BRL", dataset_version_id=source)
    inr = MetricScope(RecordOrigin.HISTORICAL, "INR", dataset_version_id=source)
    other_source = MetricScope(
        RecordOrigin.HISTORICAL, "BRL", dataset_version_id=uuid4()
    )
    run = uuid4()
    simulated = MetricScope(RecordOrigin.SIMULATED, "INR", simulation_run_id=run)
    for other in (inr, other_source, simulated):
        with pytest.raises(ValueError, match="different sources"):
            summary([order(other, "delivered", ["1"])], historical)
    validate_mode_scope(DataMode.COMBINED, historical, run)
    validate_mode_scope(DataMode.COMBINED, simulated, run)
    with pytest.raises(ValueError):
        validate_mode_scope(DataMode.SIMULATED, historical, run)
    with pytest.raises(ValueError):
        validate_mode_scope(DataMode.COMBINED, simulated, uuid4())
    with pytest.raises(ValueError):
        validate_mode_scope(DataMode.HISTORICAL, simulated, None)


def test_unknown_status_duplicates_missing_items_and_exclusive_end():
    scope = MetricScope(RecordOrigin.HISTORICAL, "BRL", dataset_version_id=uuid4())
    known = order(scope, "delivered", ["1"])
    with pytest.raises(ValueError, match="Duplicate order"):
        summary([known, known], scope)
    with pytest.raises(ValueError, match="Unclassified"):
        summary([order(scope, "unknown", [])], scope)
    with pytest.raises(ValueError, match="no validated items"):
        summary([order(scope, "delivered", [])], scope)
    with pytest.raises(ValueError, match="outside"):
        summary([order(scope, "delivered", ["1"], END)], scope)


def test_invalid_amounts_and_scope_fail_closed():
    scope = MetricScope(RecordOrigin.HISTORICAL, "BRL", dataset_version_id=uuid4())
    for amount in (Decimal("NaN"), Decimal(-1), 1.1):
        with pytest.raises(ValueError):
            SalesItem(uuid4(), uuid4(), scope, amount)
    with pytest.raises(ValueError):
        MetricScope(RecordOrigin.SIMULATED, "INR")
    with pytest.raises(ValueError, match="must use INR"):
        MetricScope(RecordOrigin.SIMULATED, "BRL", simulation_run_id=uuid4())
    with pytest.raises(ValueError, match="must use INR"):
        MetricScope(RecordOrigin.SIMULATED, "BRL", simulation_run_id=uuid4())
    with pytest.raises(ValueError):
        MetricScope(RecordOrigin.HISTORICAL, "brl", dataset_version_id=uuid4())
