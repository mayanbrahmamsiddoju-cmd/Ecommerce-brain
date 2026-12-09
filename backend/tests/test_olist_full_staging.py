"""Validate locally acquired Olist files without persisting a source decision."""

import os
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.ingestion.catalog import DatasetSelection
from app.ingestion.raw_verification import VerificationStatus, verify_raw_files
from app.ingestion.repository import create_source, register_version
from app.ingestion.staging_service import stage_registered_csv

ROOT = Path(__file__).resolve().parents[2] / "data"
MANIFEST = ROOT / "manifests/olist_commerce/archive-967e41e04fc3.json"
RAW = ROOT / "raw/olist_commerce/archive-967e41e04fc3"


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL") or not RAW.is_dir() or not MANIFEST.is_file(),
    reason="Local Olist files and TEST_DATABASE_URL are required",
)
@pytest.mark.parametrize(
    ("file_name", "keys", "required", "amounts", "timestamps", "expected_rows"),
    [
        (
            "olist_orders_dataset.csv",
            ("order_id",),
            ("order_status", "order_purchase_timestamp"),
            (),
            ("order_purchase_timestamp",),
            99441,
        ),
        (
            "olist_order_items_dataset.csv",
            ("order_id", "order_item_id"),
            ("product_id", "price", "freight_value"),
            ("price", "freight_value"),
            ("shipping_limit_date",),
            112650,
        ),
        (
            "olist_order_payments_dataset.csv",
            ("order_id", "payment_sequential"),
            ("payment_value",),
            ("payment_value",),
            (),
            103886,
        ),
        ("olist_products_dataset.csv", ("product_id",), (), (), (), 32951),
    ],
)
def test_olist_staging_rules_and_retry(
    tmp_path, file_name, keys, required, amounts, timestamps, expected_rows
):
    pending = DatasetSelection.model_validate_json(MANIFEST.read_text(encoding="utf-8"))
    payload = pending.model_dump(mode="json")
    payload.update(
        status="SELECTED",
        license_reviewed=True,
        privacy_reviewed=True,
        rationale="Isolated test transaction; not an approval",
    )
    selection = DatasetSelection.model_validate(payload)
    engine = create_engine(os.environ["TEST_DATABASE_URL"])
    try:
        with Session(engine) as session:
            try:
                source = create_source(session, selection)
                version = register_version(session, source.id, selection.manifest)
                source.selection_review = {
                    **selection.model_dump(mode="json", exclude={"manifest"}),
                    "dataset_version_id": str(version.id),
                }
                session.flush()
                args = {
                    "batch_id": uuid4(),
                    "dataset_version_id": version.id,
                    "raw_version_dir": RAW,
                    "staging_root": tmp_path / "staging",
                    "file_name": file_name,
                    "key_columns": keys,
                    "required_columns": required,
                    "nonnegative_decimal_columns": amounts,
                    "timestamp_columns": timestamps,
                    "mapping_version": "olist-candidate-v1",
                    "transform_version": "staging-v1",
                }
                result = stage_registered_csv(session, **args)
                assert result.rows_read == expected_rows
                assert result.rows_read == result.rows_accepted + result.rows_rejected
                assert stage_registered_csv(session, **args).id == result.id
                assert all(
                    item.status == VerificationStatus.VERIFIED
                    for item in verify_raw_files(selection.manifest, RAW)
                )
            finally:
                session.rollback()
    finally:
        engine.dispose()
