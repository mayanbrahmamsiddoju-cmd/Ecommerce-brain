"""Database-level checks for reviewed commerce publication."""

import json
import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.database.models.canonical import Product
from app.database.models.ingestion import DatasetSource, DatasetVersion, IngestionBatch
from app.database.models.lineage import SourceEntityMap
from app.database.models.user import User
from app.ingestion.olist_acquisition import FILES, SOURCE_NAME
from app.ingestion.publication import PublicationError, publish_batch, validate_batch
from app.ingestion.staging_service import _artifact_hashes


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL is not set"
)
def test_publication_review_and_idempotent_retry(tmp_path, monkeypatch):
    engine = create_engine(os.environ["TEST_DATABASE_URL"])
    try:
        with Session(engine) as session:
            try:
                source_id, version_id, batch_id, product_id, admin_id = (
                    uuid4() for _ in range(5)
                )
                now = datetime.now(UTC)
                session.add(
                    User(
                        id=admin_id,
                        email=f"{admin_id}@example.com",
                        display_name="Reviewer",
                        role="ADMIN",
                        password_hash="test",
                    )
                )
                source = DatasetSource(
                    id=source_id,
                    name=SOURCE_NAME,
                    publisher="Olist",
                    source_url="https://example.com",
                    domain="sales",
                    license_name="test",
                    license_url="https://example.com",
                    attribution="test",
                    usage_restrictions="test",
                    geography="Brazil",
                    currency="BRL",
                    selection_review={
                        "dataset_version_id": str(version_id),
                        "status": "SELECTED",
                        "mapping_status": "PENDING",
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
                directory = tmp_path / str(batch_id)
                directory.mkdir()
                (directory / "manifest.json").write_text("{}", encoding="utf-8")
                (directory / "quarantine.jsonl").write_text("", encoding="utf-8")
                (directory / "staged.jsonl").write_text(
                    json.dumps(
                        {
                            "values": {
                                "product_id": "p1",
                                "product_category_name": "books",
                            }
                        }
                    )
                    + "\n",
                    encoding="utf-8",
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
                        "request": {"file_name": FILES[3]},
                        "staging_completed": True,
                        "artifact_sha256": _artifact_hashes(tmp_path, batch_id),
                    },
                )
                session.add(batch)
                session.add(
                    SourceEntityMap(
                        dataset_source_id=source_id,
                        source_entity_type="product",
                        source_record_id="p1",
                        canonical_entity_type="product",
                        canonical_entity_id=product_id,
                        mapping_method="SOURCE_PRIMARY_KEY",
                        review_status="APPROVED",
                        review_evidence="fixture key",
                        reviewed_by=admin_id,
                        reviewed_at=now,
                    )
                )
                session.flush()
                with pytest.raises(PublicationError, match="not approved"):
                    publish_batch(session, batch, directory)
                source.selection_review = {
                    "dataset_version_id": str(version_id),
                    "status": "SELECTED",
                    "mapping_status": "APPROVED_FOR_PUBLICATION",
                }
                session.flush()
                with pytest.raises(PublicationError, match="canonical validation"):
                    publish_batch(session, batch, directory)
                batch.status = "VALIDATED"
                session.flush()
                with pytest.raises(PublicationError, match="evidence"):
                    publish_batch(session, batch, directory)
                batch.status = "RUNNING"
                session.flush()
                validate_batch(session, batch, directory)
                assert session.get(Product, product_id) is None
                mapping = session.scalar(
                    select(SourceEntityMap).where(
                        SourceEntityMap.dataset_source_id == source_id
                    )
                )
                mapping.canonical_entity_id = uuid4()
                session.flush()
                with pytest.raises(PublicationError, match="stale"):
                    publish_batch(session, batch, directory)
                validate_batch(session, batch, directory)
                mapping.canonical_entity_id = product_id
                session.flush()
                with pytest.raises(PublicationError, match="stale"):
                    publish_batch(session, batch, directory)
                validate_batch(session, batch, directory)
                from app.ingestion import publication

                original_hashes = publication._artifact_hashes
                calls = 0

                def changing_hashes(root, identifier):
                    nonlocal calls
                    calls += 1
                    return original_hashes(root, identifier) if calls == 1 else {}

                with monkeypatch.context() as patch:
                    patch.setattr(publication, "_artifact_hashes", changing_hashes)
                    with pytest.raises(
                        PublicationError, match="changed during publication"
                    ):
                        publish_batch(session, batch, directory)
                assert session.get(Product, product_id) is None
                publish_batch(session, batch, directory)
                publish_batch(session, batch, directory)
                product = session.get(Product, product_id)
                assert product is not None and product.name is None
                assert batch.status == "PUBLISHED"
                assert (
                    session.scalar(
                        select(func.count())
                        .select_from(Product)
                        .where(Product.id == product_id)
                    )
                    == 1
                )

            finally:
                session.rollback()
    finally:
        engine.dispose()
