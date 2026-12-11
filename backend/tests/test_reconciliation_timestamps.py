"""Independent reconciliation of source timestamps and canonical instants."""

from datetime import UTC, datetime

import pytest

from app.ingestion.canonical_reconciliation import _verify_order_timestamp
from app.ingestion.olist_reconciliation import ReconciliationError


@pytest.mark.parametrize(
    ("source", "instant", "timezone"),
    [
        (
            "2017-02-01 12:30:00",
            datetime(2017, 2, 1, 14, 30, tzinfo=UTC),
            "America/Sao_Paulo",
        ),
        (
            "2017-07-01 12:30:00",
            datetime(2017, 7, 1, 15, 30, tzinfo=UTC),
            "America/Sao_Paulo",
        ),
        ("2017-02-01T12:30:00-03:00", datetime(2017, 2, 1, 15, 30, tzinfo=UTC), None),
    ],
)
def test_matching_timestamp(source, instant, timezone):
    _verify_order_timestamp(source, instant, timezone)


@pytest.mark.parametrize(
    ("source", "instant", "timezone"),
    [
        (
            "2017-02-01 12:30:00",
            datetime(2017, 2, 1, 15, 30, tzinfo=UTC),
            "America/Sao_Paulo",
        ),
        (
            "2017-02-18 23:30:00",
            datetime(2017, 2, 19, 1, 30, tzinfo=UTC),
            "America/Sao_Paulo",
        ),
        (
            "2017-10-15 00:30:00",
            datetime(2017, 10, 15, 3, 30, tzinfo=UTC),
            "America/Sao_Paulo",
        ),
        ("2017-02-01 12:30:00", datetime(2017, 2, 1, 14, 30, tzinfo=UTC), None),
        ("2017-02-01 12:30:00", datetime(2017, 2, 1, 14, 30), "America/Sao_Paulo"),
    ],
)
def test_rejects_unverifiable_timestamp(source, instant, timezone):
    with pytest.raises(ReconciliationError, match="timestamp"):
        _verify_order_timestamp(source, instant, timezone)
