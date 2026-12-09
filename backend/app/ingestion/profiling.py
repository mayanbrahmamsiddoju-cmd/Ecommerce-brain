"""Read-only CSV profiling for a declared, checksum-verified source file.

Profiles contain aggregates, not source row values. A profile is an inspection
artifact, not approval of the dataset, its license, or its canonical mapping.
"""

import csv
import hashlib
import io
import json
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from app.ingestion.manifests import DatasetSourceManifest
from app.ingestion.raw_verification import _resolve_file


class ProfilingError(ValueError):
    """The source cannot be safely profiled."""


@dataclass(frozen=True, slots=True)
class ColumnProfile:
    name: str
    null_count: int
    observed_types: dict[str, int]
    date_min: date | None = None
    date_max: date | None = None
    invalid_date_count: int = 0
    category_counts: dict[str, int] | None = None


@dataclass(frozen=True, slots=True)
class CsvProfile:
    path: str
    sha256: str
    row_count: int
    columns: tuple[ColumnProfile, ...]
    schema_fingerprint: str
    key_columns: tuple[str, ...]
    duplicate_key_count: int | None
    missing_key_count: int | None


def _observed_type(value: str) -> str:
    try:
        number = Decimal(value)
    except InvalidOperation:
        return "text"
    if not number.is_finite():
        return "text"
    return "integer" if number == number.to_integral_value() else "decimal"


def _source_calendar_date(value: str) -> date:
    """Parse ISO values as source calendar dates, without timezone conversion."""
    if len(value) == 10:
        return date.fromisoformat(value)
    if len(value) < 19 or value[10] not in ("T", " "):
        raise ValueError("Expected an ISO date or timestamp")
    return datetime.fromisoformat(value).date()


def profile_csv(
    manifest: DatasetSourceManifest,
    raw_version_dir: Path,
    file_name: str,
    *,
    key_columns: tuple[str, ...] = (),
    date_columns: tuple[str, ...] = (),
    category_columns: tuple[str, ...] = (),
    max_rows: int = 1_000_000,
) -> CsvProfile:
    """Profile a UTF-8 CSV; date ranges use source calendar dates.

    Duplicate key counts include every occurrence after the first. Empty and
    whitespace-only values are considered null, matching staging validation.
    Files with invalid row widths fail instead of being
    silently normalized. Category values are included only for explicitly selected,
    non-sensitive columns. The row limit bounds memory used by duplicate tracking.
    """
    if max_rows < 1:
        raise ProfilingError("max_rows must be positive")
    entry = next((item for item in manifest.files if item.path == file_name), None)
    if entry is None:
        raise ProfilingError("File is not declared in the manifest")
    root = raw_version_dir.resolve()
    path = _resolve_file(root, file_name)
    if path is None:
        raise ProfilingError("Invalid source path")
    if any(
        len(set(columns)) != len(columns)
        for columns in (key_columns, date_columns, category_columns)
    ):
        raise ProfilingError("Column selections must not contain duplicates")

    try:
        with path.open("rb") as source:
            initial = hashlib.file_digest(source, "sha256").hexdigest()
            if initial != entry.sha256:
                raise ProfilingError("Source checksum does not match manifest")
            source.seek(0)
            with io.TextIOWrapper(source, encoding="utf-8-sig", newline="") as text:
                reader = csv.reader(text, strict=True)
                header = next(reader, None)
                if not header or any(not name or not name.strip() for name in header):
                    raise ProfilingError("CSV requires nonempty column names")
                if len(set(header)) != len(header):
                    raise ProfilingError("CSV column names must be unique")
                positions = {name: index for index, name in enumerate(header)}
                if (
                    not set(key_columns + date_columns + category_columns)
                    <= positions.keys()
                ):
                    raise ProfilingError("Selected columns are absent from the CSV")
                nulls = [0] * len(header)
                types = [Counter() for _ in header]
                dates: dict[str, list[date | int | None]] = {
                    name: [None, None, 0] for name in date_columns
                }
                categories: dict[str, Counter[str]] = {
                    name: Counter() for name in category_columns
                }
                seen: set[bytes] = set()
                duplicate_keys = 0
                missing_keys = 0
                rows = 0
                for row in reader:
                    rows += 1
                    if rows > max_rows:
                        raise ProfilingError("CSV exceeds the configured row limit")
                    if len(row) != len(header):
                        raise ProfilingError("CSV contains a row with an invalid width")
                    for index, value in enumerate(row):
                        if not value.strip():
                            nulls[index] += 1
                        else:
                            types[index][_observed_type(value)] += 1
                    for name, counts in categories.items():
                        value = row[positions[name]]
                        if value.strip():
                            if len(value) > 100 or (
                                value not in counts and len(counts) >= 100
                            ):
                                raise ProfilingError(
                                    "Category values exceed safe profile limits"
                                )
                            counts[value] += 1
                    if key_columns:
                        key = [row[positions[name]] for name in key_columns]
                        if any(not value.strip() for value in key):
                            missing_keys += 1
                        else:
                            encoded = json.dumps(
                                key, ensure_ascii=False, separators=(",", ":")
                            )
                            digest = hashlib.sha256(encoded.encode("utf-8")).digest()
                            if digest in seen:
                                duplicate_keys += 1
                            else:
                                seen.add(digest)
                    for name, bounds in dates.items():
                        value = row[positions[name]]
                        if not value.strip():
                            continue
                        try:
                            parsed = _source_calendar_date(value)
                        except ValueError:
                            bounds[2] = int(bounds[2] or 0) + 1
                            continue
                        if bounds[0] is None or parsed < bounds[0]:
                            bounds[0] = parsed
                        if bounds[1] is None or parsed > bounds[1]:
                            bounds[1] = parsed
                # Verify the same open file again before accepting the profile.
                text.seek(0)
                final = hashlib.file_digest(source, "sha256").hexdigest()
                if final != initial:
                    raise ProfilingError("Source changed during profiling")
    except ProfilingError:
        raise
    except (OSError, UnicodeError, csv.Error) as exc:
        raise ProfilingError("Unable to read valid UTF-8 CSV source") from exc

    fingerprint = hashlib.sha256(
        json.dumps(header, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    columns = tuple(
        ColumnProfile(
            name=name,
            null_count=nulls[index],
            observed_types=dict(types[index]),
            date_min=dates[name][0] if name in dates else None,
            date_max=dates[name][1] if name in dates else None,
            invalid_date_count=int(dates[name][2]) if name in dates else 0,
            category_counts=dict(categories[name]) if name in categories else None,
        )
        for index, name in enumerate(header)
    )
    return CsvProfile(
        path=file_name,
        sha256=initial,
        row_count=rows,
        columns=columns,
        schema_fingerprint=fingerprint,
        key_columns=key_columns,
        duplicate_key_count=duplicate_keys if key_columns else None,
        missing_key_count=missing_keys if key_columns else None,
    )
