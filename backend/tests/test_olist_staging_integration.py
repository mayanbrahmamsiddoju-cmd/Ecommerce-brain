"""Optional integration check against the locally acquired, uncommitted Olist file."""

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

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "data/manifests/olist_commerce/archive-967e41e04fc3.json"
RAW = ROOT / "data/raw/olist_commerce/archive-967e41e04fc3"


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL") or not RAW.is_dir() or not MANIFEST.is_file(),
    reason="Local Olist raw files and TEST_DATABASE_URL are required",
)
def test_real_orders_staging_is_repeatable_and_preserves_raw(tmp_path):
    pending = DatasetSelection.model_validate_json(MANIFEST.read_text(encoding="utf-8"))
    # This is a test-only review, not a persisted source approval.
    payload = pending.model_dump(mode="json")
    payload.update(
        status="SELECTED",
        license_reviewed=True,
        privacy_reviewed=True,
        rationale="Isolated test transaction; not a source selection decision",
    )
    selection = DatasetSelection.model_validate(payload)
    assert all(
        result.status == VerificationStatus.VERIFIED
        for result in verify_raw_files(selection.manifest, RAW)
    )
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
                arguments = {
                    "batch_id": uuid4(),
                    "dataset_version_id": version.id,
                    "raw_version_dir": RAW,
                    "staging_root": tmp_path / "staging",
                    "file_name": "olist_orders_dataset.csv",
                    "required_columns": (
                        "order_id",
                        "customer_id",
                        "order_status",
                        "order_purchase_timestamp",
                    ),
                    "key_columns": ("order_id",),
                    "mapping_version": "olist-review-v1",
                    "transform_version": "staging-v1",
                }
                batch = stage_registered_csv(session, **arguments)
                assert batch.rows_read == 99441
                assert batch.rows_rejected == 0
                assert stage_registered_csv(session, **arguments).id == batch.id
                assert all(
                    result.status == VerificationStatus.VERIFIED
                    for result in verify_raw_files(selection.manifest, RAW)
                )
            finally:
                session.rollback()
    finally:
        engine.dispose()
