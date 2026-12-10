"""Business-calendar windows, expressed as half-open UTC intervals."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

BUSINESS_TIMEZONE = ZoneInfo("Asia/Kolkata")


@dataclass(frozen=True, slots=True)
class BusinessDayWindow:
    """One India business date with inclusive start and exclusive end."""

    business_date: date
    start_utc: datetime
    end_utc: datetime
    timezone: str = "Asia/Kolkata"


def business_day_window(day: date) -> BusinessDayWindow:
    """Convert an India calendar date into UTC boundaries [start, end)."""
    if isinstance(day, datetime) or not isinstance(day, date):
        raise TypeError("A business date, not a timestamp, is required")
    start = datetime.combine(day, time.min, tzinfo=BUSINESS_TIMEZONE)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=BUSINESS_TIMEZONE)
    return BusinessDayWindow(day, start.astimezone(UTC), end.astimezone(UTC))


def yesterday_window(now: datetime) -> BusinessDayWindow:
    """Resolve yesterday using an explicitly timezone-aware current instant."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Current time must be timezone-aware")
    local_date = now.astimezone(BUSINESS_TIMEZONE).date()
    return business_day_window(local_date - timedelta(days=1))


def comparison_windows(day: date) -> tuple[BusinessDayWindow, BusinessDayWindow]:
    """Return the immediately previous day and equivalent prior-week weekday."""
    return (
        business_day_window(day - timedelta(days=1)),
        business_day_window(day - timedelta(days=7)),
    )
