"""Typed Olist commerce field mappings; these do not publish or approve links.

Source timestamps are retained as written. Naive timestamps become UTC
instants only when a documented timezone is supplied and the local time is
unambiguous. Publication requires separate validation and review.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class OlistMappingError(ValueError):
    """A source row cannot be represented without inventing or losing data."""


@dataclass(frozen=True, slots=True)
class SourceContext:
    dataset_version_id: UUID
    batch_id: UUID
    mapping_version: str
    transform_version: str

    def __post_init__(self) -> None:
        if not self.mapping_version.strip() or not self.transform_version.strip():
            raise OlistMappingError("Mapping and transformation versions are required")


@dataclass(frozen=True, slots=True)
class SourceTimestamp:
    original: str
    utc_instant: datetime | None


@dataclass(frozen=True, slots=True)
class OlistOrder:
    context: SourceContext
    source_id: str
    customer_source_id: str | None
    status: str
    purchased_at: SourceTimestamp


@dataclass(frozen=True, slots=True)
class OlistProduct:
    context: SourceContext
    source_id: str
    category: str | None


@dataclass(frozen=True, slots=True)
class OlistOrderItem:
    context: SourceContext
    order_source_id: str
    item_source_id: str
    product_source_id: str
    seller_source_id: str | None
    price: Decimal
    freight: Decimal
    currency: str = "BRL"


@dataclass(frozen=True, slots=True)
class OlistPayment:
    context: SourceContext
    order_source_id: str
    payment_source_id: str
    payment_type: str | None
    amount: Decimal
    currency: str = "BRL"


def _required(values: dict[str, str], field: str) -> str:
    value = values.get(field)
    if not isinstance(value, str) or not value.strip():
        raise OlistMappingError(f"Missing required source field: {field}")
    return value


def _optional(values: dict[str, str], field: str) -> str | None:
    value = values.get(field)
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not value.strip():
        raise OlistMappingError(f"Invalid source field: {field}")
    return value


def _amount(values: dict[str, str], field: str) -> Decimal:
    text = _required(values, field)
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        raise OlistMappingError(f"Invalid source amount: {field}") from exc
    if not amount.is_finite() or amount < 0:
        raise OlistMappingError(f"Invalid source amount: {field}")
    # NUMERIC(18,2) must not silently round or overflow source values.
    if amount.as_tuple().exponent < -2 or amount >= Decimal(10000000000000000):
        raise OlistMappingError(f"Source amount exceeds supported precision: {field}")
    return amount


def _timestamp(
    values: dict[str, str], field: str, source_timezone: str | None = None
) -> SourceTimestamp:
    text = _required(values, field)
    if len(text) < 19 or text[10] not in ("T", " "):
        raise OlistMappingError(f"Invalid source timestamp: {field}")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise OlistMappingError(f"Invalid source timestamp: {field}") from exc
    instant = parsed.astimezone(UTC) if parsed.utcoffset() is not None else None
    if instant is None and source_timezone is not None:
        try:
            zone = ZoneInfo(source_timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise OlistMappingError("Invalid documented source timezone") from exc
        candidates = set()
        for fold in (0, 1):
            candidate = parsed.replace(tzinfo=zone, fold=fold).astimezone(UTC)
            if candidate.astimezone(zone).replace(tzinfo=None) == parsed:
                candidates.add(candidate)
        if len(candidates) != 1:
            raise OlistMappingError(
                f"Ambiguous or nonexistent source timestamp: {field}"
            )
        instant = candidates.pop()
    return SourceTimestamp(original=text, utc_instant=instant)


def map_order(
    values: dict[str, str],
    context: SourceContext,
    *,
    source_timezone: str | None = None,
) -> OlistOrder:
    return OlistOrder(
        context=context,
        source_id=_required(values, "order_id"),
        customer_source_id=_optional(values, "customer_id"),
        status=_required(values, "order_status"),
        purchased_at=_timestamp(values, "order_purchase_timestamp", source_timezone),
    )


def map_product(values: dict[str, str], context: SourceContext) -> OlistProduct:
    return OlistProduct(
        context=context,
        source_id=_required(values, "product_id"),
        category=_optional(values, "product_category_name"),
    )


def map_order_item(values: dict[str, str], context: SourceContext) -> OlistOrderItem:
    return OlistOrderItem(
        context=context,
        order_source_id=_required(values, "order_id"),
        item_source_id=_required(values, "order_item_id"),
        product_source_id=_required(values, "product_id"),
        seller_source_id=_optional(values, "seller_id"),
        price=_amount(values, "price"),
        freight=_amount(values, "freight_value"),
    )


def map_payment(values: dict[str, str], context: SourceContext) -> OlistPayment:
    return OlistPayment(
        context=context,
        order_source_id=_required(values, "order_id"),
        payment_source_id=_required(values, "payment_sequential"),
        payment_type=_optional(values, "payment_type"),
        amount=_amount(values, "payment_value"),
    )
