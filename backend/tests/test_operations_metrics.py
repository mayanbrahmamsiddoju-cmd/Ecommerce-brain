from decimal import Decimal

import pytest

from app.business.metrics.operations import (
    AvailabilityBasis,
    ConversionDenominator,
    click_through_rate,
    conversion_rate,
    inventory_available,
)


def test_inventory_reports_reservation_basis():
    gross = inventory_available(Decimal(10))
    net = inventory_available(Decimal(10), reserved=Decimal("2.5"))
    assert (gross.quantity, gross.basis) == (Decimal(10), AvailabilityBasis.ON_HAND)
    assert (net.quantity, net.basis) == (
        Decimal("7.5"),
        AvailabilityBasis.LESS_RESERVED,
    )
    with pytest.raises(ValueError):
        inventory_available(Decimal(1), reserved=Decimal(2))


def test_rates_use_named_denominator_and_handle_zero():
    assert click_through_rate(clicks=2, impressions=10) == Decimal("0.2")
    assert click_through_rate(clicks=0, impressions=0) is None
    assert conversion_rate(
        conversions=2, denominator=4, denominator_kind=ConversionDenominator.CLICKS
    ) == Decimal("0.5")
    assert (
        conversion_rate(
            conversions=0,
            denominator=0,
            denominator_kind=ConversionDenominator.SESSIONS,
        )
        is None
    )
    with pytest.raises(ValueError):
        click_through_rate(clicks=11, impressions=10)
    with pytest.raises(ValueError):
        conversion_rate(
            conversions=1, denominator=0, denominator_kind=ConversionDenominator.CLICKS
        )
    with pytest.raises(TypeError):
        conversion_rate(conversions=1, denominator=2, denominator_kind="CLICKS")
