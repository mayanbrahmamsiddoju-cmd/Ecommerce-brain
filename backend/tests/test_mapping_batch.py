"""Database checks for staged Olist identity proposals."""

import json
import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.database.models.ingestion import DatasetSource, DatasetVersion, IngestionBatch
from app.database.models.lineage import SourceEntityMap
from app.ingestion.mapping_batch import (
    MappingBatchError,
    create_pending_source_mappings,
)
from app.ingestion.olist_acquisition import FILES, SOURCE_NAME
from app.ingestion.staging_service import _artifact_hashes


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL is not set"
)
def test_mapping_proposals_are_pending_stable_and_checksum_verified(tmp_path):
    engine = create_engine(os.environ["TEST_DATABASE_URL"])
    try:
        with Session(engine) as session:
            now = datetime.now(UTC)
            source_id, version_id, batch_id = uuid4(), uuid4(), uuid4()
            session.add(
                DatasetSource(
                    id=source_id,
                    name=SOURCE_NAME,
                    publisher="fixture",
                    source_url="https://example.com",
                    domain="sales",
                    license_name="fixture",
                    license_url="https://example.com",
                    attribution="fixture",
                    usage_restrictions="test",
                    geography="Brazil",
                    currency="BRL",
                    selection_review={
                        "dataset_version_id": str(version_id),
                        "status": "SELECTED",
                    },
                )
            )
            session.flush()
            session.add(
                DatasetVersion(
                    id=version_id,
                    source_id=source_id,
                    version_label="fixture",
                    checksum="a" * 64,
                    file_manifest={},
                    retrieved_at=now,
                )
            )
            session.flush()
            directory = tmp_path / str(batch_id)
            directory.mkdir()
            (directory / "manifest.json").write_text("{}", encoding="utf-8")
            (directory / "quarantine.jsonl").write_text("", encoding="utf-8")
            data = directory / "staged.jsonl"
            data.write_text(
                json.dumps({"values": {"product_id": "p1"}}) + "\n", encoding="utf-8"
            )
            batch = IngestionBatch(
                id=batch_id,
                dataset_version_id=version_id,
                status="RUNNING",
                started_at=now,
                rows_read=1,
                rows_accepted=1,
                rows_rejected=0,
                mapping_version="fixture",
                transform_version="fixture",
                validation_summary={
                    "request": {"file_name": FILES[3], "key_columns": ["product_id"]},
                    "staging_completed": True,
                    "artifact_sha256": _artifact_hashes(tmp_path, batch_id),
                },
            )
            session.add(batch)
            session.flush()
            assert create_pending_source_mappings(session, batch_id, directory) == (
                1,
                1,
            )
            mapping = session.scalar(
                select(SourceEntityMap).where(
                    SourceEntityMap.dataset_source_id == source_id
                )
            )
            assert mapping.review_status == "PENDING_REVIEW"
            assert create_pending_source_mappings(session, batch_id, directory) == (
                1,
                0,
            )
            assert mapping.canonical_entity_id is not None
            data.write_text("{}\n", encoding="utf-8")
            with pytest.raises(MappingBatchError, match="checksum"):
                create_pending_source_mappings(session, batch_id, directory)
            session.rollback()
    finally:
        engine.dispose()
