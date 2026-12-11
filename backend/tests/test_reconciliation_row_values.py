"""Reconciliation must detect row-level differences hidden by aggregate totals."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from app.ingestion.canonical_reconciliation import _verify_source_rows
from app.ingestion.olist_acquisition import FILES
from app.ingestion.olist_reconciliation import ReconciliationError


class RowsSession:
    def __init__(self, orders, items):
        self.responses = iter((orders, items))

    def execute(self, statement):
        return iter(next(self.responses))


def test_item_prices_cannot_be_swapped_without_detection(tmp_path, monkeypatch):
    (tmp_path / FILES[0]).write_text(
        "order_id,order_status,order_purchase_timestamp\no1,delivered,2017-02-01T12:30:00Z\n",
        encoding="utf-8",
    )
    (tmp_path / FILES[1]).write_text(
        "order_id,order_item_id,price,freight_value,product_id\no1,1,10.00,2.00,p1\no1,2,20.00,3.00,p1\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "app.ingestion.canonical_reconciliation.verify_raw_files", lambda *_: ()
    )
    orders = [
        (
            "o1",
            "delivered",
            "2017-02-01T12:30:00Z",
            datetime(2017, 2, 1, 12, 30, tzinfo=UTC),
        )
    ]
    version = uuid4()
    items = [
        (
            json.dumps(["o1", "1"]),
            Decimal("20.00"),
            Decimal("2.00"),
            1,
            "p1",
            "HISTORICAL",
            version,
            version,
        ),
        (
            json.dumps(["o1", "2"]),
            Decimal("10.00"),
            Decimal("3.00"),
            1,
            "p1",
            "HISTORICAL",
            version,
            version,
        ),
    ]
    with pytest.raises(ReconciliationError, match="item values"):
        _verify_source_rows(
            RowsSession(orders, items), None, tmp_path, uuid4(), uuid4(), None
        )


def test_row_reconciliation_excludes_only_recorded_source_lines(tmp_path, monkeypatch):
    (tmp_path / FILES[0]).write_text(
        "order_id,order_status,order_purchase_timestamp\n"
        "good,delivered,2017-02-01T12:30:00Z\n"
        "excluded,delivered,2017-02-18 23:30:00\n",
        encoding="utf-8",
    )
    (tmp_path / FILES[1]).write_text(
        "order_id,order_item_id,price,freight_value,product_id\n"
        "good,1,10.00,2.00,p1\nexcluded,1,5.00,1.00,p1\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "app.ingestion.canonical_reconciliation.verify_raw_files", lambda *_: ()
    )
    version = uuid4()
    orders = [
        (
            "good",
            "delivered",
            "2017-02-01T12:30:00Z",
            datetime(2017, 2, 1, 12, 30, tzinfo=UTC),
        )
    ]
    items = [
        (
            json.dumps(["good", "1"]),
            Decimal("10.00"),
            Decimal("2.00"),
            1,
            "p1",
            "HISTORICAL",
            version,
            version,
        )
    ]
    _verify_source_rows(
        RowsSession(orders, items),
        None,
        tmp_path,
        uuid4(),
        uuid4(),
        None,
        frozenset({3}),
        frozenset({3}),
    )
    with pytest.raises(ReconciliationError, match="order identities"):
        _verify_source_rows(
            RowsSession(orders, items), None, tmp_path, uuid4(), uuid4(), None
        )
