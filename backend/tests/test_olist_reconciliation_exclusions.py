"""Source reconciliation must account for complete quarantine cohorts."""

from decimal import Decimal

import pytest
from test_olist_reconciliation import manifest_for

from app.ingestion.olist_reconciliation import (
    ReconciliationError,
    reconcile_olist_statuses,
)


def source(tmp_path):
    return manifest_for(
        tmp_path,
        b"order_id,order_status\na,delivered\nb,canceled\nc,delivered\n",
        b"order_id,order_item_id,price\na,1,12.30\nb,1,5.00\nc,1,3.00\n",
    )


def test_excluded_order_and_dependents_are_not_in_aggregate(tmp_path):
    result = reconcile_olist_statuses(
        source(tmp_path),
        tmp_path,
        excluded_order_lines=frozenset({3}),
        excluded_item_lines=frozenset({3}),
    )
    assert len(result) == 1
    assert result[0].status == "delivered"
    assert result[0].orders == 2
    assert result[0].item_rows == 2
    assert result[0].merchandise_brl == Decimal("15.30")


@pytest.mark.parametrize(
    ("order_lines", "item_lines", "message"),
    [
        ({3}, set(), "parent order"),
        (set(), {3}, "parent order"),
        ({99}, set(), "references"),
        (set(), {99}, "references"),
    ],
)
def test_invalid_exclusions_fail_closed(tmp_path, order_lines, item_lines, message):
    with pytest.raises(ReconciliationError, match=message):
        reconcile_olist_statuses(
            source(tmp_path),
            tmp_path,
            excluded_order_lines=frozenset(order_lines),
            excluded_item_lines=frozenset(item_lines),
        )
