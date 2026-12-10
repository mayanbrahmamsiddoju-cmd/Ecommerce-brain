from datetime import UTC, date, datetime

import pytest

from app.business.time.windows import (
    business_day_window,
    comparison_windows,
    yesterday_window,
)


def test_business_day_uses_half_open_utc_boundaries():
    window = business_day_window(date(2025, 1, 1))
    assert window.start_utc == datetime(2024, 12, 31, 18, 30, tzinfo=UTC)
    assert window.end_utc == datetime(2025, 1, 1, 18, 30, tzinfo=UTC)
    assert window.timezone == "Asia/Kolkata"
    assert window.start_utc <= window.start_utc < window.end_utc
    assert not window.start_utc <= window.end_utc < window.end_utc


def test_yesterday_uses_india_date_even_before_utc_midnight():
    window = yesterday_window(datetime(2025, 1, 1, 20, 0, tzinfo=UTC))
    assert window.business_date == date(2025, 1, 1)


def test_yesterday_rejects_naive_time():
    with pytest.raises(ValueError, match="timezone-aware"):
        yesterday_window(datetime(2025, 1, 1))


def test_prior_day_and_prior_weekday_windows():
    previous_day, prior_week = comparison_windows(date(2025, 1, 1))
    assert previous_day.business_date == date(2024, 12, 31)
    assert prior_week.business_date == date(2024, 12, 25)
    assert prior_week.business_date.weekday() == date(2025, 1, 1).weekday()


def test_business_day_does_not_accept_timestamp():
    with pytest.raises(TypeError):
        business_day_window(datetime(2025, 1, 1, tzinfo=UTC))
