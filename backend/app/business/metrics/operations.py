"""Deterministic operational metric formulas; input coverage is caller-owned."""

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum


class AvailabilityBasis(StrEnum):
    ON_HAND = "ON_HAND"
    LESS_RESERVED = "LESS_RESERVED"


class ConversionDenominator(StrEnum):
    CLICKS = "CLICKS"
    SESSIONS = "SESSIONS"


@dataclass(frozen=True, slots=True)
class InventoryAvailability:
    quantity: Decimal
    basis: AvailabilityBasis


def inventory_available(
    on_hand: Decimal, *, reserved: Decimal | None = None
) -> InventoryAvailability:
    """Compute availability without assuming missing reservation data is zero."""
    _nonnegative_decimal(on_hand)
    if reserved is None:
        return InventoryAvailability(on_hand, AvailabilityBasis.ON_HAND)
    _nonnegative_decimal(reserved)
    if reserved > on_hand:
        raise ValueError("Reserved quantity cannot exceed on-hand quantity")
    return InventoryAvailability(on_hand - reserved, AvailabilityBasis.LESS_RESERVED)


def _nonnegative_decimal(value: Decimal) -> None:
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
        raise ValueError("Quantity must be a non-negative finite Decimal")


def _count(value: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("Count must be a non-negative integer")


def click_through_rate(*, clicks: int, impressions: int) -> Decimal | None:
    """CTR when clicks and impressions have compatible source definitions."""
    _count(clicks)
    _count(impressions)
    if clicks > impressions:
        raise ValueError("Clicks cannot exceed impressions for this metric")
    return Decimal(clicks) / Decimal(impressions) if impressions else None


def conversion_rate(
    *, conversions: int, denominator: int, denominator_kind: ConversionDenominator
) -> Decimal | None:
    """Calculate a rate for a source-defined click or session denominator.

    A source can have multiple conversions per denominator unit, so no upper
    bound is imposed without additional source-specific semantics.
    """
    _count(conversions)
    _count(denominator)
    if not isinstance(denominator_kind, ConversionDenominator):
        raise TypeError("A supported conversion denominator is required")
    if denominator == 0:
        if conversions:
            raise ValueError("Conversions require a nonzero denominator")
        return None
    return Decimal(conversions) / Decimal(denominator)
