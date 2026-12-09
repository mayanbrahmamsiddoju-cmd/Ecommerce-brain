"""Narrow validation rules for source staging."""

from datetime import datetime
from decimal import Decimal, InvalidOperation


def valid_nonnegative_decimals(
    row: list[str], positions: dict[str, int], columns: tuple[str, ...]
) -> bool:
    """Validate present values without changing their original representation."""
    for name in columns:
        value = row[positions[name]].strip()
        if not value:
            continue  # Requiredness is checked separately.
        try:
            amount = Decimal(value)
        except InvalidOperation:
            return False
        if not amount.is_finite() or amount < 0:
            return False
    return True


def valid_iso_timestamps(
    row: list[str], positions: dict[str, int], columns: tuple[str, ...]
) -> bool:
    """Validate optional ISO timestamps without assigning or converting timezones."""
    for name in columns:
        value = row[positions[name]].strip()
        if not value:
            continue  # Requiredness is checked separately.
        if len(value) < 19 or value[10] not in ("T", " "):
            return False
        try:
            datetime.fromisoformat(value)
        except ValueError:
            return False
    return True
