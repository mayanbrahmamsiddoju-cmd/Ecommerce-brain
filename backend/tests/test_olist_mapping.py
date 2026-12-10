from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from app.ingestion.olist_mapping import (
    OlistMappingError,
    SourceContext,
    map_order,
    map_order_item,
    map_payment,
    map_product,
)


@pytest.fixture
def context():
    return SourceContext(uuid4(), uuid4(), "mapping-v1", "transform-v1")


def test_orders_preserve_naive_time_and_do_not_invent_utc(context):
    order = map_order(
        {
            "order_id": "order-1",
            "order_status": "delivered",
            "order_purchase_timestamp": "2017-02-01 12:30:00",
        },
        context,
    )
    assert order.source_id == "order-1"
    assert order.customer_source_id is None
    assert order.purchased_at.original == "2017-02-01 12:30:00"
    assert order.purchased_at.utc_instant is None
    assert order.context == context


def test_orders_normalize_only_explicit_offset(context):
    order = map_order(
        {
            "order_id": "order-1",
            "order_status": "delivered",
            "order_purchase_timestamp": "2017-02-01T12:30:00-03:00",
        },
        context,
    )
    assert order.purchased_at.utc_instant == datetime(2017, 2, 1, 15, 30, tzinfo=UTC)


def test_items_and_payments_preserve_brl_and_separate_freight(context):
    item = map_order_item(
        {
            "order_id": "o1",
            "order_item_id": "1",
            "product_id": "p1",
            "price": "12.30",
            "freight_value": "4.25",
        },
        context,
    )
    payment = map_payment(
        {"order_id": "o1", "payment_sequential": "1", "payment_value": "16.55"},
        context,
    )
    assert (item.order_source_id, item.item_source_id, item.product_source_id) == (
        "o1",
        "1",
        "p1",
    )
    assert item.price == Decimal("12.30")
    assert item.freight == Decimal("4.25")
    assert item.currency == payment.currency == "BRL"
    assert payment.amount == Decimal("16.55")
    assert payment.order_source_id == "o1"


def test_product_name_is_not_fabricated(context):
    product = map_product({"product_id": "p1", "product_category_name": ""}, context)
    assert product.category is None
    assert not hasattr(product, "name")


@pytest.mark.parametrize(
    "value", ["NaN", "Infinity", "-1", "1.001", "10000000000000000", "bad"]
)
def test_invalid_money_is_rejected(context, value):
    with pytest.raises(OlistMappingError):
        map_payment(
            {"order_id": "o1", "payment_sequential": "1", "payment_value": value},
            context,
        )


def test_missing_keys_and_invalid_timestamp_are_rejected(context):
    with pytest.raises(OlistMappingError):
        map_product({"product_id": " "}, context)
    with pytest.raises(OlistMappingError):
        map_order(
            {
                "order_id": "o1",
                "order_status": "delivered",
                "order_purchase_timestamp": "2017-01-01",
            },
            context,
        )
