"""Independent source-to-canonical reconciliation in PostgreSQL."""

import hashlib
import json
import os
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database.models.canonical import Order, OrderItem, Product
from app.database.models.ingestion import DatasetSource, DatasetVersion, IngestionBatch
from app.database.models.lineage import ProvenanceRecord, SourceEntityMap
from app.database.models.user import User
from app.ingestion.canonical_reconciliation import reconcile_published_olist
from app.ingestion.manifests import DatasetSourceManifest
from app.ingestion.olist_acquisition import FILES, SOURCE_NAME
from app.ingestion.olist_reconciliation import ReconciliationError


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL is not set"
)
def test_reconciliation_matches_source_and_rejects_changed_amount(tmp_path):
    now = datetime.now(UTC)
    files = []
    for name, content in (
        (
            FILES[0],
            b"order_id,order_status,order_purchase_timestamp\no1,delivered,2017-02-01T12:30:00-03:00\n",
        ),
        (
            FILES[1],
            b"order_id,order_item_id,price,freight_value,product_id\no1,1,12.30,4.25,p1\n",
        ),
    ):
        (tmp_path / name).write_bytes(content)
        files.append({"path": name, "sha256": hashlib.sha256(content).hexdigest()})
    manifest = DatasetSourceManifest.model_validate(
        {
            "source_name": SOURCE_NAME,
            "publisher": "fixture",
            "source_url": "https://example.com",
            "license_id": "fixture",
            "license_url": "https://example.com",
            "attribution_text": "fixture",
            "usage_restrictions": "fixture",
            "retrieved_at": now.isoformat(),
            "source_version": "fixture",
            "files": files,
            "geography": "Brazil",
            "currency": "BRL",
        }
    ).model_dump(mode="json")
    checksum = hashlib.sha256(
        json.dumps(
            manifest, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode()
    ).hexdigest()
    engine = create_engine(os.environ["TEST_DATABASE_URL"])
    try:
        with Session(engine) as session:
            source_id, version_id, order_batch_id, item_batch_id = (
                uuid4() for _ in range(4)
            )
            order_id, item_id, product_id = (uuid4() for _ in range(3))
            admin_id = uuid4()
            session.add(
                User(
                    id=admin_id,
                    email=f"{admin_id}@example.com",
                    display_name="Reviewer",
                    role="ADMIN",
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
                        "mapping_status": "APPROVED_FOR_PUBLICATION",
                    },
                )
            )
            session.flush()
            session.add(
                DatasetVersion(
                    id=version_id,
                    source_id=source_id,
                    version_label="fixture",
                    checksum=checksum,
                    file_manifest=manifest,
                    retrieved_at=now,
                )
            )
            session.flush()
            for batch_id, name in (
                (order_batch_id, FILES[0]),
                (item_batch_id, FILES[1]),
            ):
                session.add(
                    IngestionBatch(
                        id=batch_id,
                        dataset_version_id=version_id,
                        status="PUBLISHED",
                        started_at=now,
                        rows_read=1,
                        rows_accepted=1,
                        rows_rejected=0,
                        mapping_version="v1",
                        transform_version="v1",
                        validation_summary={
                            "request": {"file_name": name},
                            "staging_completed": True,
                            "artifact_sha256": {},
                            "canonical_validation": {
                                "status": "PASSED",
                                "artifact_sha256": {},
                                "mapping_version": "v1",
                                "transform_version": "v1",
                            },
                        },
                    )
                )
            session.flush()
            order_prov, item_prov, product_prov = (uuid4() for _ in range(3))
            for prov_id, batch_id, key in (
                (order_prov, order_batch_id, "o1"),
                (item_prov, item_batch_id, '["o1","1"]'),
                (product_prov, item_batch_id, "p1"),
            ):
                session.add(
                    ProvenanceRecord(
                        id=prov_id,
                        record_origin="HISTORICAL",
                        dataset_version_id=version_id,
                        ingestion_batch_id=batch_id,
                        source_record_id=key,
                        mapping_version="v1",
                        transform_version="v1",
                    )
                )
            for kind, key, entity_id in (
                ("order", "o1", order_id),
                ("order_item", '["o1","1"]', item_id),
            ):
                session.add(
                    SourceEntityMap(
                        dataset_source_id=source_id,
                        source_entity_type=kind,
                        source_record_id=key,
                        canonical_entity_type=kind,
                        canonical_entity_id=entity_id,
                        mapping_method="SOURCE_PRIMARY_KEY",
                        review_status="APPROVED",
                        review_evidence="fixture",
                        reviewed_by=admin_id,
                        reviewed_at=now,
                    )
                )
            session.flush()
            session.add(Product(id=product_id, provenance_id=product_prov))
            session.add(
                Order(
                    id=order_id,
                    provenance_id=order_prov,
                    placed_at=datetime(2017, 2, 1, 15, 30, tzinfo=UTC),
                    source_placed_at="2017-02-01T12:30:00-03:00",
                    status="delivered",
                    currency="BRL",
                )
            )
            session.flush()
            item = OrderItem(
                id=item_id,
                provenance_id=item_prov,
                order_id=order_id,
                product_id=product_id,
                quantity=1,
                price=Decimal("12.30"),
                freight=Decimal("4.25"),
                currency="BRL",
            )
            session.add(item)
            session.flush()
            result = reconcile_published_olist(
                session, dataset_version_id=version_id, raw_version_dir=tmp_path
            )
            assert result[0].merchandise_brl == Decimal("12.30")
            order = session.get(Order, order_id)
            order.placed_at = now
            session.flush()
            with pytest.raises(ReconciliationError, match="timestamp"):
                reconcile_published_olist(
                    session, dataset_version_id=version_id, raw_version_dir=tmp_path
                )
            order.placed_at = datetime(2017, 2, 1, 15, 30, tzinfo=UTC)
            session.flush()
            item_lineage = session.get(ProvenanceRecord, item_prov)
            mapping = next(
                entry
                for entry in session.query(SourceEntityMap).filter_by(
                    dataset_source_id=source_id, canonical_entity_id=item_id
                )
            )
            item_lineage.source_record_id = '["other-order","1"]'
            mapping.source_record_id = item_lineage.source_record_id
            session.flush()
            with pytest.raises(ReconciliationError, match="relationship"):
                reconcile_published_olist(
                    session, dataset_version_id=version_id, raw_version_dir=tmp_path
                )
            item_lineage.source_record_id = '["o1","1"]'
            mapping.source_record_id = item_lineage.source_record_id
            session.flush()
            item.freight = Decimal("4.26")
            session.flush()
            with pytest.raises(ReconciliationError, match="item values"):
                reconcile_published_olist(
                    session, dataset_version_id=version_id, raw_version_dir=tmp_path
                )
            item.freight = Decimal("4.25")
            product_lineage = session.get(ProvenanceRecord, product_prov)
            product_lineage.source_record_id = "wrong-product"
            session.flush()
            with pytest.raises(ReconciliationError, match="item values"):
                reconcile_published_olist(
                    session, dataset_version_id=version_id, raw_version_dir=tmp_path
                )
            product_lineage.source_record_id = "p1"
            item.price = Decimal("12.31")
            session.flush()
            with pytest.raises(ReconciliationError, match="do not match"):
                reconcile_published_olist(
                    session, dataset_version_id=version_id, raw_version_dir=tmp_path
                )
            session.rollback()
    finally:
        engine.dispose()
