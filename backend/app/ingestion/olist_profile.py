"""Profile the locally prepared Olist commerce candidate without selecting it."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from app.ingestion.catalog import DatasetSelection
from app.ingestion.olist_acquisition import SOURCE_NAME, SOURCE_VERSION
from app.ingestion.profiling import profile_csv

# Key candidates are checked for uniqueness, not automatically approved as
# canonical identities or evidence of relationships across datasets.
_PROFILE_OPTIONS = {
    "olist_orders_dataset.csv": {
        "key_columns": ("order_id",),
        "date_columns": ("order_purchase_timestamp",),
        "category_columns": ("order_status",),
    },
    "olist_order_items_dataset.csv": {"key_columns": ("order_id", "order_item_id")},
    "olist_order_payments_dataset.csv": {
        "key_columns": ("order_id", "payment_sequential"),
    },
    "olist_products_dataset.csv": {"key_columns": ("product_id",)},
}


def profile_candidate(data_root: Path) -> dict:
    """Return aggregate profiles after verifying the candidate's raw checksums.

    Calendar dates retain their source semantics; profiling does not grant
    selection approval or establish foreign-key relationships.
    """
    manifest_path = data_root / "manifests" / SOURCE_NAME / f"{SOURCE_VERSION}.json"
    selection = DatasetSelection.model_validate_json(
        manifest_path.read_text(encoding="utf-8")
    )
    if (
        selection.manifest.source_name != SOURCE_NAME
        or selection.manifest.source_version != SOURCE_VERSION
    ):
        raise ValueError("Manifest is not the expected Olist candidate")
    raw_dir = data_root / "raw" / SOURCE_NAME / SOURCE_VERSION
    profiles = []
    for file_name, options in _PROFILE_OPTIONS.items():
        profile = profile_csv(selection.manifest, raw_dir, file_name, **options)
        profiles.append(asdict(profile))
    return {
        "source_name": SOURCE_NAME,
        "source_version": SOURCE_VERSION,
        "source_status": selection.status.value,
        "geography": selection.manifest.geography,
        "currency": selection.manifest.currency,
        "profiles": profiles,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Profile prepared Olist commerce files"
    )
    parser.add_argument("--data-root", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(profile_candidate(args.data_root), default=str, indent=2))


if __name__ == "__main__":
    main()
