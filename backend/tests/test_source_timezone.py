"""Source timezone conversion and historical daylight-saving boundaries."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.ingestion.olist_mapping import OlistMappingError, SourceContext, map_order


def test_documented_timezone_converts_unambiguous_local_timestamp():
    context = SourceContext(uuid4(), uuid4(), "mapping-v1", "transform-v1")
    order = map_order(
        {
            "order_id": "order-1",
            "order_status": "delivered",
            "order_purchase_timestamp": "2017-02-01 12:30:00",
        },
        context,
        source_timezone="America/Sao_Paulo",
    )
    assert order.purchased_at.utc_instant == datetime(2017, 2, 1, 14, 30, tzinfo=UTC)
    assert order.purchased_at.original == "2017-02-01 12:30:00"


@pytest.mark.parametrize(
    ("timestamp", "expected"),
    [
        ("2017-02-01 12:30:00", datetime(2017, 2, 1, 14, 30, tzinfo=UTC)),
        ("2017-07-01 12:30:00", datetime(2017, 7, 1, 15, 30, tzinfo=UTC)),
    ],
)
def test_sao_paulo_historical_offsets(timestamp, expected):
    context = SourceContext(uuid4(), uuid4(), "mapping-v1", "transform-v1")
    order = map_order(
        {
            "order_id": "o1",
            "order_status": "delivered",
            "order_purchase_timestamp": timestamp,
        },
        context,
        source_timezone="America/Sao_Paulo",
    )
    assert order.purchased_at.utc_instant == expected


@pytest.mark.parametrize(
    ("timezone", "timestamp"),
    [
        ("America/Sao_Paulo", "2017-02-18 23:30:00"),
        ("America/Sao_Paulo", "2017-10-15 00:30:00"),
        ("America/New_York", "2023-03-12 02:30:00"),
        ("America/New_York", "2023-11-05 01:30:00"),
    ],
)
def test_timezone_rejects_gaps_and_overlaps(timezone, timestamp):
    context = SourceContext(uuid4(), uuid4(), "mapping-v1", "transform-v1")
    with pytest.raises(OlistMappingError, match="Ambiguous or nonexistent"):
        map_order(
            {
                "order_id": "o1",
                "order_status": "delivered",
                "order_purchase_timestamp": timestamp,
            },
            context,
            source_timezone=timezone,
        )
