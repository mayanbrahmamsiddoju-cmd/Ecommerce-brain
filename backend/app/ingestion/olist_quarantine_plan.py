"""Build a read-only, checksum-bound quarantine plan for staged Olist data.

The plan is not a publication approval. Source keys are used only in memory;
outputs contain source line numbers and reason codes, never source identifiers.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.ingestion.olist_acquisition import FILES
from app.ingestion.olist_mapping import OlistMappingError, _timestamp
from app.ingestion.staging_service import StagingBatchConflict, _artifact_hashes


class QuarantinePlanError(ValueError):
    """Staged data cannot safely produce a quarantine plan."""


@dataclass(frozen=True, slots=True)
class StagedInput:
    batch_id: UUID
    artifact_sha256: dict[str, str]
    expected_rows: int


@dataclass(frozen=True, slots=True)
class ExcludedRow:
    file_name: str
    source_end_line: int
    reason: str


@dataclass(frozen=True, slots=True)
class QuarantinePlan:
    source_timezone: str
    excluded: tuple[ExcludedRow, ...]
    rows_read: tuple[tuple[str, int], ...]


def _records(root: Path, batch: StagedInput):
    try:
        with (root / str(batch.batch_id) / "staged.jsonl").open(
            encoding="utf-8"
        ) as stream:
            for line in stream:
                row = json.loads(line)
                if (
                    not isinstance(row, dict)
                    or not isinstance(row.get("source_end_line"), int)
                    or isinstance(row["source_end_line"], bool)
                    or row["source_end_line"] < 2
                    or not isinstance(row.get("values"), dict)
                ):
                    raise QuarantinePlanError("Invalid staged record")
                yield row["source_end_line"], row["values"]
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise QuarantinePlanError("Cannot read staged records") from exc


def _key(values: dict, field: str) -> str:
    value = values.get(field)
    if not isinstance(value, str) or not value.strip():
        raise QuarantinePlanError("Staged record is missing a source key")
    return value


def plan_olist_quarantine(
    staging_root: Path, batches: dict[str, StagedInput], *, source_timezone: str
) -> QuarantinePlan:
    """Identify ambiguous orders and their dependents without mutating artifacts.

    Inputs must be obtained from the exact reviewed version's catalog batches.
    Unknown timezones, invalid timestamps, orphaned children, duplicate order
    keys and changed artifact hashes fail the whole plan rather than being
    misclassified as DST exclusions.
    """
    if set(batches) != set(FILES) or len(
        {batch.batch_id for batch in batches.values()}
    ) != len(FILES):
        raise QuarantinePlanError(
            "Exactly one distinct batch per Olist file is required"
        )
    try:
        ZoneInfo(source_timezone)
    except (ZoneInfoNotFoundError, ValueError, TypeError) as exc:
        raise QuarantinePlanError("A valid source timezone is required") from exc

    def verify() -> None:
        for batch in batches.values():
            try:
                actual = _artifact_hashes(staging_root, batch.batch_id)
            except StagingBatchConflict as exc:
                raise QuarantinePlanError(
                    "Staging artifacts cannot be verified"
                ) from exc
            if actual != batch.artifact_sha256:
                raise QuarantinePlanError("Staging artifact checksum mismatch")

    verify()
    excluded: list[ExcludedRow] = []
    order_keys: set[str] = set()
    excluded_orders: set[str] = set()
    counts: list[tuple[str, int]] = []
    for filename in FILES:
        count = 0
        for line, values in _records(staging_root, batches[filename]):
            count += 1
            if filename == FILES[0]:
                order_id = _key(values, "order_id")
                if order_id in order_keys:
                    raise QuarantinePlanError("Duplicate staged order key")
                order_keys.add(order_id)
                try:
                    instant = _timestamp(
                        values, "order_purchase_timestamp", source_timezone
                    )
                except OlistMappingError as exc:
                    if not str(exc).startswith(
                        "Ambiguous or nonexistent source timestamp:"
                    ):
                        raise QuarantinePlanError(
                            "Invalid staged order timestamp"
                        ) from exc
                    excluded_orders.add(order_id)
                    excluded.append(
                        ExcludedRow(filename, line, "AMBIGUOUS_OR_NONEXISTENT_TIME")
                    )
                else:
                    if instant.utc_instant is None:
                        raise QuarantinePlanError("Order timestamp has no UTC instant")
            elif filename in (FILES[1], FILES[2]):
                order_id = _key(values, "order_id")
                if order_id not in order_keys:
                    raise QuarantinePlanError("Staged child references a missing order")
                if order_id in excluded_orders:
                    excluded.append(
                        ExcludedRow(filename, line, "PARENT_ORDER_TIME_UNRESOLVED")
                    )
        if count != batches[filename].expected_rows:
            raise QuarantinePlanError("Staged row count does not match catalog")
        counts.append((filename, count))
    verify()
    return QuarantinePlan(source_timezone, tuple(excluded), tuple(counts))
