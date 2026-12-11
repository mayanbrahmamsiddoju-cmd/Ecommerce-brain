"""Read-only source-level Olist reconciliation; not an eligibility approval."""

import argparse
import csv
import json
from collections import defaultdict
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from app.ingestion.catalog import DatasetSelection
from app.ingestion.manifests import DatasetSourceManifest
from app.ingestion.olist_acquisition import FILES, SOURCE_NAME
from app.ingestion.raw_verification import VerificationStatus, verify_raw_files


class ReconciliationError(ValueError):
    """The source files do not support a trustworthy reconciliation."""


@dataclass(frozen=True, slots=True)
class StatusAggregate:
    status: str
    orders: int
    orders_without_items: int
    item_rows: int
    merchandise_brl: Decimal


def _verify(manifest: DatasetSourceManifest, root: Path) -> None:
    names = {entry.path for entry in manifest.files}
    if not {FILES[0], FILES[1]}.issubset(names):
        raise ReconciliationError("Manifest must include orders and items")
    if any(
        result.status != VerificationStatus.VERIFIED
        for result in verify_raw_files(manifest, root)
    ):
        raise ReconciliationError("Source file verification failed")


def _required(row: dict[str, str], column: str) -> str:
    value = row.get(column)
    if not isinstance(value, str) or not value.strip():
        raise ReconciliationError(f"Missing source field: {column}")
    return value


def _rows(stream, required: set[str]):
    reader = csv.DictReader(stream, strict=True)
    if reader.fieldnames is None or not required.issubset(reader.fieldnames):
        raise ReconciliationError("Invalid source schema")
    if len(reader.fieldnames) != len(set(reader.fieldnames)):
        raise ReconciliationError("Duplicate source columns")
    for row in reader:
        if None in row or None in row.values():
            raise ReconciliationError("Malformed source row")
        yield reader.line_num, row


def reconcile_olist_statuses(
    manifest: DatasetSourceManifest,
    raw_version_dir: Path,
    *,
    excluded_order_lines: frozenset[int] = frozenset(),
    excluded_item_lines: frozenset[int] = frozenset(),
) -> tuple[StatusAggregate, ...]:
    """Aggregate source item prices by status, excluding freight, without writes.

    Exact same-source keys are checked for uniqueness and referential integrity.
    Exclusions refer to CSV record end lines and must cover both an excluded
    order and every one of its items. Callers must independently verify that the
    exclusion set is an authorized, checksum-bound quarantine plan. Output is
    not evidence of UTC time coverage or approval of canonical joins.
    """
    if manifest.source_name != SOURCE_NAME or manifest.currency != "BRL":
        raise ReconciliationError("Olist reconciliation requires the BRL Olist source")
    _verify(manifest, raw_version_dir)
    orders: dict[str, str] = {}
    excluded_orders: set[str] = set()
    seen_order_exclusions: set[int] = set()
    seen_item_exclusions: set[int] = set()
    order_counts: dict[str, int] = defaultdict(int)
    with (raw_version_dir / FILES[0]).open(encoding="utf-8-sig", newline="") as stream:
        for line, row in _rows(stream, {"order_id", "order_status"}):
            key = _required(row, "order_id")
            status = _required(row, "order_status")
            if key in orders:
                raise ReconciliationError("Duplicate order key")
            orders[key] = status
            if line in excluded_order_lines:
                seen_order_exclusions.add(line)
                excluded_orders.add(key)
            else:
                order_counts[status] += 1

    seen_items: set[tuple[str, str]] = set()
    orders_with_items: set[str] = set()
    item_counts: dict[str, int] = defaultdict(int)
    totals: dict[str, Decimal] = defaultdict(Decimal)
    with (raw_version_dir / FILES[1]).open(encoding="utf-8-sig", newline="") as stream:
        for line, row in _rows(stream, {"order_id", "order_item_id", "price"}):
            order_id = _required(row, "order_id")
            key = (order_id, _required(row, "order_item_id"))
            if key in seen_items:
                raise ReconciliationError("Duplicate order item key")
            seen_items.add(key)
            status = orders.get(order_id)
            if status is None:
                raise ReconciliationError("Order item references an unknown order")
            try:
                amount = Decimal(_required(row, "price"))
            except InvalidOperation as exc:
                raise ReconciliationError("Invalid item price") from exc
            if not amount.is_finite() or amount < 0 or amount.as_tuple().exponent < -2:
                raise ReconciliationError("Invalid item price")
            excluded = line in excluded_item_lines
            if excluded != (order_id in excluded_orders):
                raise ReconciliationError(
                    "Excluded item does not match its parent order"
                )
            if excluded:
                seen_item_exclusions.add(line)
                continue
            orders_with_items.add(order_id)
            item_counts[status] += 1
            totals[status] += amount

    if (
        seen_order_exclusions != excluded_order_lines
        or seen_item_exclusions != excluded_item_lines
    ):
        raise ReconciliationError("Exclusion references do not match source rows")
    _verify(manifest, raw_version_dir)
    missing: dict[str, int] = defaultdict(int)
    for order_id, status in orders.items():
        if order_id not in excluded_orders and order_id not in orders_with_items:
            missing[status] += 1
    return tuple(
        StatusAggregate(
            status, count, missing[status], item_counts[status], totals[status]
        )
        for status, count in sorted(order_counts.items())
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Read-only Olist source reconciliation"
    )
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--raw-dir", type=Path, required=True)
    args = parser.parse_args()
    selection = DatasetSelection.model_validate_json(
        args.manifest.read_text(encoding="utf-8")
    )
    results = reconcile_olist_statuses(selection.manifest, args.raw_dir)
    print(json.dumps([asdict(result) for result in results], default=str, indent=2))


if __name__ == "__main__":
    main()
