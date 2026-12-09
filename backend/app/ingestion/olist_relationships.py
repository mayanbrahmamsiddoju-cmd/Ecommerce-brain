"""Inspect candidate Olist relationships without publishing or approving joins."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from app.ingestion.catalog import DatasetSelection
from app.ingestion.olist_acquisition import SOURCE_NAME, SOURCE_VERSION
from app.ingestion.relationship_profiling import profile_relationship

_CANDIDATES = (
    (
        "olist_orders_dataset.csv",
        "order_id",
        "olist_order_items_dataset.csv",
        "order_id",
    ),
    (
        "olist_orders_dataset.csv",
        "order_id",
        "olist_order_payments_dataset.csv",
        "order_id",
    ),
    (
        "olist_products_dataset.csv",
        "product_id",
        "olist_order_items_dataset.csv",
        "product_id",
    ),
)


def inspect_relationships(data_root: Path) -> dict:
    """Return aggregate relationship evidence for the prepared source version."""
    manifest_path = data_root / "manifests" / SOURCE_NAME / f"{SOURCE_VERSION}.json"
    selection = DatasetSelection.model_validate_json(
        manifest_path.read_text(encoding="utf-8")
    )
    if (
        selection.manifest.source_name != SOURCE_NAME
        or selection.manifest.source_version != SOURCE_VERSION
    ):
        raise ValueError("Manifest is not the expected Olist source")
    raw_dir = data_root / "raw" / SOURCE_NAME / SOURCE_VERSION
    profiles = [
        asdict(
            profile_relationship(
                selection.manifest,
                raw_dir,
                parent_file=parent_file,
                parent_column=parent_column,
                child_file=child_file,
                child_column=child_column,
            )
        )
        for parent_file, parent_column, child_file, child_column in _CANDIDATES
    ]
    return {
        "source_name": SOURCE_NAME,
        "source_version": SOURCE_VERSION,
        "note": "Candidate evidence only; no canonical links or joins are approved.",
        "relationships": profiles,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Inspect Olist candidate relationships"
    )
    parser.add_argument("--data-root", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(inspect_relationships(args.data_root), indent=2))


if __name__ == "__main__":
    main()
