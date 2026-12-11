"""Read-only, checksum-verified assessment of Olist purchase-time ambiguity."""

import csv
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

from app.ingestion.catalog import DatasetSelection
from app.ingestion.olist_acquisition import FILES
from app.ingestion.olist_mapping import OlistMappingError, _timestamp
from app.ingestion.raw_verification import VerificationStatus, verify_raw_files

ROOT = Path(__file__).resolve().parents[2] / "data"
MANIFEST = ROOT / "manifests" / "olist_commerce" / "archive-967e41e04fc3.json"
RAW = ROOT / "raw" / "olist_commerce" / "archive-967e41e04fc3"


def main() -> None:
    selection = DatasetSelection.model_validate_json(
        MANIFEST.read_text(encoding="utf-8")
    )

    def check() -> None:
        results = verify_raw_files(selection.manifest, RAW)
        if any(result.status != VerificationStatus.VERIFIED for result in results):
            raise ValueError("Raw source checksum verification failed")

    check()
    invalid: set[str] = set()
    statuses: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    total = 0
    with (RAW / FILES[0]).open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            total += 1
            try:
                _timestamp(row, "order_purchase_timestamp", "America/Sao_Paulo")
            except OlistMappingError as exc:
                invalid.add(row["order_id"])
                statuses[row["order_status"]] += 1
                reason = (
                    "ambiguous_or_nonexistent"
                    if "Ambiguous or nonexistent" in str(exc)
                    else "invalid"
                )
                reasons[reason] += 1

    linked_items = linked_payments = 0
    item_value = payment_value = Decimal(0)
    with (RAW / FILES[1]).open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            if row["order_id"] in invalid:
                linked_items += 1
                item_value += Decimal(row["price"])
    with (RAW / FILES[2]).open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            if row["order_id"] in invalid:
                linked_payments += 1
                payment_value += Decimal(row["payment_value"])
    check()
    print(
        json.dumps(
            {
                "timezone": "America/Sao_Paulo",
                "timezone_basis": "owner-authorized assumption; publisher timezone unverified",
                "orders_scanned": total,
                "orders_ambiguous_or_invalid": len(invalid),
                "timestamp_failure_reasons": dict(reasons),
                "excluded_order_status_counts": dict(statuses),
                "linked_item_rows": linked_items,
                "linked_item_price_brl": str(item_value),
                "linked_payment_rows": linked_payments,
                "linked_payment_value_brl": str(payment_value),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
