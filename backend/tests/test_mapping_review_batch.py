"""Exercise batch identity review against the isolated test database."""

import json
import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.database.models.audit_event import AuditEvent
from app.database.models.ingestion import DatasetSource, DatasetVersion, IngestionBatch
from app.database.models.lineage import SourceEntityMap
from app.database.models.user import User
from app.ingestion.mapping_batch import MappingBatchError
from app.ingestion.mapping_review_batch import review_source_key_batch
from app.ingestion.olist_acquisition import FILES, SOURCE_NAME
from app.ingestion.staging_service import _artifact_hashes


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL is not set"
)
def test_review_checks_digest_actor_retry_and_audit(tmp_path):
    engine = create_engine(os.environ["TEST_DATABASE_URL"])
    try:
        with Session(engine) as session:
            now = datetime.now(UTC)
            source_id, version_id, batch_id, admin_id, analyst_id = (
                uuid4() for _ in range(5)
            )
            for user_id, role in ((admin_id, "ADMIN"), (analyst_id, "ANALYST")):
                session.add(
                    User(
                        id=user_id,
                        email=f"{user_id}@example.com",
                        display_name=role,
                        role=role,
                        password_hash="fixture",
                    )
                )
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
                    usage_restrictions="fixture",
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
            (directory / "staged.jsonl").write_text(
                json.dumps({"values": {"product_id": "p1"}}) + "\n", encoding="utf-8"
            )
            hashes = _artifact_hashes(tmp_path, batch_id)
            session.add(
                IngestionBatch(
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
                        "request": {
                            "file_name": FILES[3],
                            "key_columns": ["product_id"],
                        },
                        "staging_completed": True,
                        "artifact_sha256": hashes,
                    },
                )
            )
            session.flush()
            kwargs = {
                "evidence": "Reviewed source primary keys",
                "staged_sha256": hashes["staged.jsonl"],
                "request_id": "fixture-request",
            }
            with pytest.raises(PermissionError):
                review_source_key_batch(
                    session, batch_id, directory, reviewer_id=analyst_id, **kwargs
                )
            with pytest.raises(MappingBatchError, match="digest"):
                review_source_key_batch(
                    session,
                    batch_id,
                    directory,
                    reviewer_id=admin_id,
                    **{**kwargs, "staged_sha256": "0" * 64},
                )
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(SourceEntityMap)
                    .where(SourceEntityMap.dataset_source_id == source_id)
                )
                == 0
            )
            assert review_source_key_batch(
                session, batch_id, directory, reviewer_id=admin_id, **kwargs
            ) == (1, 1)
            assert review_source_key_batch(
                session, batch_id, directory, reviewer_id=admin_id, **kwargs
            ) == (1, 0)
            mapping = session.scalar(
                select(SourceEntityMap).where(
                    SourceEntityMap.dataset_source_id == source_id
                )
            )
            assert (
                mapping.review_status == "APPROVED" and mapping.reviewed_by == admin_id
            )
            events = session.scalars(
                select(AuditEvent).where(
                    AuditEvent.resource_id == batch_id,
                    AuditEvent.action == "SOURCE_MAPPING_BATCH_REVIEWED",
                )
            ).all()
            assert len(events) == 1
            assert events[0].after_data["staged_sha256"] == hashes["staged.jsonl"]
            mapping.review_status = "REJECTED"
            session.flush()
            with pytest.raises(MappingBatchError, match="conflicts"):
                review_source_key_batch(
                    session, batch_id, directory, reviewer_id=admin_id, **kwargs
                )
            assert mapping.review_status == "REJECTED"
            session.rollback()
    finally:
        engine.dispose()
