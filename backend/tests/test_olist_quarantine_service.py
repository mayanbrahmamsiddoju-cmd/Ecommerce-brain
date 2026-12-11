"""Verify transaction-owned time quarantine and idempotent retries."""

import json
import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.database.models.canonical import Order
from app.database.models.ingestion import (
    DataQualityIssue,
    DatasetSource,
    DatasetVersion,
    IngestionBatch,
)
from app.database.models.lineage import SourceEntityMap
from app.database.models.user import User
from app.ingestion.olist_acquisition import FILES, SOURCE_NAME
from app.ingestion.olist_quarantine_service import (
    QuarantineConflict,
    record_olist_quarantine,
)
from app.ingestion.publication import PublicationError, publish_batch, validate_batch
from app.ingestion.staging_service import _artifact_hashes


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL is not set"
)
def test_record_quarantine_retry_and_rollback(tmp_path):
    engine = create_engine(os.environ["TEST_DATABASE_URL"])
    try:
        with Session(engine) as session:
            source_id, version_id = uuid4(), uuid4()
            now = datetime.now(UTC)
            source = DatasetSource(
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
                    "mapping_status": "APPROVED_FOR_PUBLICATION",
                    "source_timezone": "America/Sao_Paulo",
                    "source_timezone_evidence": "Test assumption, not source evidence",
                },
            )
            session.add(source)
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
            admin_id, good_id = uuid4(), uuid4()
            session.add(
                User(
                    id=admin_id,
                    email=f"{admin_id}@example.com",
                    display_name="Reviewer",
                    role="ADMIN",
                    password_hash="test",
                )
            )
            session.flush()
            session.add(
                SourceEntityMap(
                    dataset_source_id=source_id,
                    source_entity_type="order",
                    source_record_id="good",
                    canonical_entity_type="order",
                    canonical_entity_id=good_id,
                    mapping_method="SOURCE_PRIMARY_KEY",
                    review_status="APPROVED",
                    review_evidence="fixture",
                    reviewed_by=admin_id,
                    reviewed_at=now,
                )
            )
            rows = {
                FILES[0]: [
                    {
                        "order_id": "good",
                        "order_status": "delivered",
                        "order_purchase_timestamp": "2017-02-01 12:00:00",
                    },
                    {
                        "order_id": "ambiguous",
                        "order_purchase_timestamp": "2017-02-18 23:30:00",
                    },
                ],
                FILES[1]: [{"order_id": "ambiguous"}],
                FILES[2]: [{"order_id": "ambiguous"}],
                FILES[3]: [{"product_id": "p1"}],
            }
            batches = {}
            for name in FILES:
                batch_id = uuid4()
                batches[name] = batch_id
                directory = tmp_path / str(batch_id)
                directory.mkdir()
                (directory / "manifest.json").write_text("{}", encoding="utf-8")
                (directory / "quarantine.jsonl").write_text("", encoding="utf-8")
                (directory / "staged.jsonl").write_text(
                    "".join(
                        json.dumps({"source_end_line": index + 2, "values": row}) + "\n"
                        for index, row in enumerate(rows[name])
                    ),
                    encoding="utf-8",
                )
                session.add(
                    IngestionBatch(
                        id=batch_id,
                        dataset_version_id=version_id,
                        status="RUNNING",
                        started_at=now,
                        rows_read=len(rows[name]),
                        rows_accepted=len(rows[name]),
                        rows_rejected=0,
                        mapping_version="fixture",
                        transform_version="fixture",
                        validation_summary={
                            "request": {"file_name": name},
                            "staging_completed": True,
                            "artifact_sha256": _artifact_hashes(tmp_path, batch_id),
                        },
                    )
                )
            session.flush()
            first = record_olist_quarantine(session, version_id, tmp_path)
            assert first["created"] is True
            assert first["excluded_counts"] == {
                FILES[0]: 1,
                FILES[1]: 1,
                FILES[2]: 1,
                FILES[3]: 0,
            }
            second = record_olist_quarantine(session, version_id, tmp_path)
            assert (
                second["created"] is False
                and second["plan_sha256"] == first["plan_sha256"]
            )
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(DataQualityIssue)
                    .join(
                        IngestionBatch, DataQualityIssue.batch_id == IngestionBatch.id
                    )
                    .where(IngestionBatch.dataset_version_id == version_id)
                )
                == 3
            )
            order_batch = session.get(IngestionBatch, batches[FILES[0]])
            order_dir = tmp_path / str(order_batch.id)
            validate_batch(session, order_batch, order_dir)
            publish_batch(session, order_batch, order_dir)
            publish_batch(session, order_batch, order_dir)
            assert session.get(Order, good_id) is not None
            assert (
                session.scalar(
                    select(func.count()).select_from(Order).where(Order.id == good_id)
                )
                == 1
            )
            issue = session.scalar(
                select(DataQualityIssue).where(
                    DataQualityIssue.batch_id == order_batch.id
                )
            )
            issue.details = {"plan_sha256": "tampered"}
            session.flush()
            with pytest.raises(QuarantineConflict, match="do not match"):
                record_olist_quarantine(session, version_id, tmp_path, verify_only=True)
            with pytest.raises(PublicationError, match="quarantine plan"):
                publish_batch(session, order_batch, order_dir)
            issue.details = {"plan_sha256": first["plan_sha256"]}
            session.flush()
            source.selection_review = {
                **source.selection_review,
                "source_timezone_evidence": "changed",
            }
            session.flush()
            with pytest.raises(QuarantineConflict, match="do not match"):
                record_olist_quarantine(session, version_id, tmp_path)
            session.rollback()
            assert session.get(DatasetVersion, version_id) is None
    finally:
        engine.dispose()
