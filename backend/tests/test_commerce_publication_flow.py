"""Exercise the reviewed publication path against the test database."""

import hashlib
import json
import os
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.business.metrics.sales import DataMode, MetricScope, RecordOrigin, SalesPolicy
from app.business.sales.repository import (
    SalesDataUnavailable,
    VerifiedCoverage,
    query_sales_summary,
)
from app.business.sales.service import historical_sales_summary
from app.database.models.canonical import Order, OrderItem, Payment, Product
from app.database.models.ingestion import DatasetSource, DatasetVersion, IngestionBatch
from app.database.models.lineage import ProvenanceRecord, SourceEntityMap
from app.database.models.user import User
from app.ingestion.canonical_reconciliation import reconcile_published_olist
from app.ingestion.manifests import DatasetSourceManifest
from app.ingestion.olist_acquisition import FILES, SOURCE_NAME
from app.ingestion.olist_reconciliation import ReconciliationError
from app.ingestion.publication import PublicationError, publish_batch, validate_batch
from app.ingestion.staging_service import _artifact_hashes


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL is not set"
)
def test_commerce_publication_relationships_and_rollback(tmp_path):
    engine = create_engine(os.environ["TEST_DATABASE_URL"])
    try:
        with Session(engine) as session:
            now = datetime.now(UTC)
            source_id, version_id, admin_id = uuid4(), uuid4(), uuid4()
            session.add(
                User(
                    id=admin_id,
                    email=f"{admin_id}@example.com",
                    display_name="Reviewer",
                    role="ADMIN",
                    password_hash="test",
                )
            )
            session.add(
                DatasetSource(
                    id=source_id,
                    name=SOURCE_NAME,
                    publisher="Olist",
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
                        "source_timezone": "America/Sao_Paulo",
                        "source_timezone_evidence": "Project assumption; source timezone not verified",
                        "coverage_start_utc": "2017-02-01T00:00:00Z",
                        "coverage_end_utc": "2017-02-02T00:00:00Z",
                        "coverage_evidence": "fixture-reviewed-coverage",
                        "sales_policy": {
                            "version": "fixture",
                            "eligible_statuses": ["delivered"],
                            "cancelled_statuses": ["cancelled"],
                            "other_statuses": [],
                        },
                    },
                )
            )
            session.flush()
            raw_dir = tmp_path / "raw"
            raw_dir.mkdir()
            raw_files = []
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
                (raw_dir / name).write_bytes(content)
                raw_files.append(
                    {"path": name, "sha256": hashlib.sha256(content).hexdigest()}
                )
            manifest = DatasetSourceManifest.model_validate(
                {
                    "source_name": SOURCE_NAME,
                    "publisher": "Olist",
                    "source_url": "https://example.com",
                    "license_id": "fixture",
                    "license_url": "https://example.com",
                    "attribution_text": "fixture",
                    "usage_restrictions": "fixture",
                    "retrieved_at": now.isoformat(),
                    "source_version": "fixture",
                    "files": raw_files,
                    "geography": "Brazil",
                    "currency": "BRL",
                }
            ).model_dump(mode="json")
            checksum = hashlib.sha256(
                json.dumps(
                    manifest, sort_keys=True, ensure_ascii=False, separators=(",", ":")
                ).encode("utf-8")
            ).hexdigest()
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

            def add_map(kind, key, entity_id):
                session.add(
                    SourceEntityMap(
                        dataset_source_id=source_id,
                        source_entity_type=kind,
                        source_record_id=key,
                        canonical_entity_type=kind,
                        canonical_entity_id=entity_id,
                        mapping_method="SOURCE_PRIMARY_KEY",
                        review_status="APPROVED",
                        review_evidence="fixture key",
                        reviewed_by=admin_id,
                        reviewed_at=now,
                    )
                )

            def add_batch(file_name, rows):
                batch_id = uuid4()
                directory = tmp_path / str(batch_id)
                directory.mkdir()
                (directory / "manifest.json").write_text("{}", encoding="utf-8")
                (directory / "quarantine.jsonl").write_text("", encoding="utf-8")
                (directory / "staged.jsonl").write_text(
                    "".join(json.dumps({"values": row}) + "\n" for row in rows),
                    encoding="utf-8",
                )
                batch = IngestionBatch(
                    id=batch_id,
                    dataset_version_id=version_id,
                    status="RUNNING",
                    started_at=now,
                    rows_read=len(rows),
                    rows_accepted=len(rows),
                    rows_rejected=0,
                    mapping_version="fixture",
                    transform_version="fixture",
                    validation_summary={
                        "request": {"file_name": file_name},
                        "staging_completed": True,
                        "artifact_sha256": _artifact_hashes(tmp_path, batch_id),
                    },
                )
                session.add(batch)
                session.flush()
                return batch, directory

            product_id, order_id, item_id, payment_id = (uuid4() for _ in range(4))
            add_map("product", "p1", product_id)
            add_map("order", "o1", order_id)
            add_map("order_item", '["o1","1"]', item_id)
            add_map("payment", '["o1","1"]', payment_id)
            session.flush()
            product_batch, product_dir = add_batch(FILES[3], [{"product_id": "p1"}])
            order_batch, order_dir = add_batch(
                FILES[0],
                [
                    {
                        "order_id": "o1",
                        "order_status": "delivered",
                        "order_purchase_timestamp": "2017-02-01T12:30:00-03:00",
                    }
                ],
            )
            item_batch, item_dir = add_batch(
                FILES[1],
                [
                    {
                        "order_id": "o1",
                        "order_item_id": "1",
                        "product_id": "p1",
                        "price": "12.30",
                        "freight_value": "4.25",
                    }
                ],
            )
            payment_batch, payment_dir = add_batch(
                FILES[2],
                [
                    {
                        "order_id": "o1",
                        "payment_sequential": "1",
                        "payment_value": "16.55",
                    }
                ],
            )
            for batch, directory in (
                (product_batch, product_dir),
                (order_batch, order_dir),
                (item_batch, item_dir),
                (payment_batch, payment_dir),
            ):
                validate_batch(session, batch, directory)
                assert batch.status == "VALIDATED"
                assert (
                    batch.validation_summary["canonical_validation"]["status"]
                    == "PASSED"
                )
                publish_batch(session, batch, directory)
                publish_batch(session, batch, directory)
            assert session.get(Order, order_id).placed_at == datetime(
                2017, 2, 1, 15, 30, tzinfo=UTC
            )
            assert session.get(Product, product_id).name is None
            assert session.get(OrderItem, item_id).price == Decimal("12.30")
            assert session.get(Payment, payment_id).amount == Decimal("16.55")
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(Payment)
                    .where(Payment.id == payment_id)
                )
                == 1
            )

            reconciled = reconcile_published_olist(
                session, dataset_version_id=version_id, raw_version_dir=raw_dir
            )
            assert len(reconciled) == 1
            assert reconciled[0].merchandise_brl == Decimal("12.30")
            canonical_item = session.get(OrderItem, item_id)
            canonical_item.price = Decimal("12.31")
            session.flush()
            with pytest.raises(ReconciliationError, match="do not match"):
                reconcile_published_olist(
                    session, dataset_version_id=version_id, raw_version_dir=raw_dir
                )
            canonical_item.price = Decimal("12.30")
            session.flush()

            scope = MetricScope(
                RecordOrigin.HISTORICAL, "BRL", dataset_version_id=version_id
            )
            start = datetime(2017, 2, 1, tzinfo=UTC)
            end = datetime(2017, 2, 2, tzinfo=UTC)
            policy = SalesPolicy(
                "fixture",
                frozenset({"delivered"}),
                frozenset({"cancelled"}),
                frozenset(),
            )
            coverage = VerifiedCoverage(scope, start, end, "fixture-reviewed-coverage")
            wrong_scope = MetricScope(
                RecordOrigin.HISTORICAL, "INR", dataset_version_id=version_id
            )
            wrong_coverage = VerifiedCoverage(
                wrong_scope, start, end, "fixture-reviewed-coverage"
            )
            with pytest.raises(SalesDataUnavailable, match="currency does not match"):
                query_sales_summary(
                    session,
                    mode=DataMode.HISTORICAL,
                    scope=wrong_scope,
                    start=start,
                    end=end,
                    policy=policy,
                    coverage=wrong_coverage,
                )
            wrong_scope = MetricScope(
                RecordOrigin.HISTORICAL, "INR", dataset_version_id=version_id
            )
            wrong_coverage = VerifiedCoverage(
                wrong_scope, start, end, "fixture-reviewed-coverage"
            )
            with pytest.raises(SalesDataUnavailable, match="currency does not match"):
                query_sales_summary(
                    session,
                    mode=DataMode.HISTORICAL,
                    scope=wrong_scope,
                    start=start,
                    end=end,
                    policy=policy,
                    coverage=wrong_coverage,
                )
            source = session.get(DatasetSource, source_id)
            original_review = source.selection_review
            source.selection_review = {
                key: value
                for key, value in original_review.items()
                if key != "sales_policy"
            }
            session.flush()
            with pytest.raises(
                SalesDataUnavailable, match="sales eligibility is unavailable"
            ):
                query_sales_summary(
                    session,
                    mode=DataMode.HISTORICAL,
                    scope=scope,
                    start=start,
                    end=end,
                    policy=policy,
                    coverage=coverage,
                )
            source.selection_review = original_review
            session.flush()
            source = session.get(DatasetSource, source_id)
            original_review = source.selection_review
            source.selection_review = {
                key: value
                for key, value in original_review.items()
                if key != "sales_policy"
            }
            session.flush()
            with pytest.raises(
                SalesDataUnavailable, match="sales eligibility is unavailable"
            ):
                query_sales_summary(
                    session,
                    mode=DataMode.HISTORICAL,
                    scope=scope,
                    start=start,
                    end=end,
                    policy=policy,
                    coverage=coverage,
                )
            source.selection_review = original_review
            session.flush()
            wrong_policy = SalesPolicy(
                "fixture",
                frozenset({"cancelled"}),
                frozenset({"delivered"}),
                frozenset(),
            )
            with pytest.raises(SalesDataUnavailable, match="reviewed policy"):
                query_sales_summary(
                    session,
                    mode=DataMode.HISTORICAL,
                    scope=scope,
                    start=start,
                    end=end,
                    policy=wrong_policy,
                    coverage=coverage,
                )
            wrong_policy = SalesPolicy(
                "fixture",
                frozenset({"cancelled"}),
                frozenset({"delivered"}),
                frozenset(),
            )
            with pytest.raises(SalesDataUnavailable, match="reviewed policy"):
                query_sales_summary(
                    session,
                    mode=DataMode.HISTORICAL,
                    scope=scope,
                    start=start,
                    end=end,
                    policy=wrong_policy,
                    coverage=coverage,
                )
            invalid_coverage = VerifiedCoverage(scope, start, end, "unreviewed")
            with pytest.raises(SalesDataUnavailable, match="Reviewed source coverage"):
                query_sales_summary(
                    session,
                    mode=DataMode.HISTORICAL,
                    scope=scope,
                    start=start,
                    end=end,
                    policy=policy,
                    coverage=invalid_coverage,
                )
            result = query_sales_summary(
                session,
                mode=DataMode.HISTORICAL,
                scope=scope,
                start=start,
                end=end,
                policy=policy,
                coverage=coverage,
            )
            assert result.gmv == Decimal("12.30")
            assert result.eligible_order_count == 1
            assert result.coverage_start == start
            assert result.coverage_end == end
            assert result.coverage_evidence == "fixture-reviewed-coverage"
            assert result.source_timezone == "America/Sao_Paulo"
            assert (
                result.source_timezone_evidence
                == "Project assumption; source timezone not verified"
            )
            item_mapping = session.scalar(
                select(SourceEntityMap).where(
                    SourceEntityMap.dataset_source_id == source_id,
                    SourceEntityMap.canonical_entity_id == item_id,
                )
            )
            item_mapping.review_status = "REJECTED"
            session.flush()
            with pytest.raises(SalesDataUnavailable, match="row counts"):
                query_sales_summary(
                    session,
                    mode=DataMode.HISTORICAL,
                    scope=scope,
                    start=start,
                    end=end,
                    policy=policy,
                    coverage=coverage,
                )
            item_mapping.review_status = "APPROVED"
            item_provenance = session.get(
                ProvenanceRecord, session.get(OrderItem, item_id).provenance_id
            )
            item_provenance.transform_version = "changed"
            session.flush()
            with pytest.raises(SalesDataUnavailable, match="row counts"):
                query_sales_summary(
                    session,
                    mode=DataMode.HISTORICAL,
                    scope=scope,
                    start=start,
                    end=end,
                    policy=policy,
                    coverage=coverage,
                )
            item_provenance.transform_version = item_batch.transform_version
            item_provenance.source_record_id = '["other-order","1"]'
            item_mapping.source_record_id = item_provenance.source_record_id
            session.flush()
            with pytest.raises(
                SalesDataUnavailable, match="source relationship mismatch"
            ):
                query_sales_summary(
                    session,
                    mode=DataMode.HISTORICAL,
                    scope=scope,
                    start=start,
                    end=end,
                    policy=policy,
                    coverage=coverage,
                )
            item_provenance.source_record_id = '["o1","1"]'
            item_mapping.source_record_id = item_provenance.source_record_id
            session.flush()
            source = session.get(DatasetSource, source_id)
            original_review = source.selection_review
            source.selection_review = {
                **original_review,
                "source_timezone": "America/Sao_Paulo",
                "source_timezone_evidence": "changed after publication",
            }
            session.flush()
            with pytest.raises(
                SalesDataUnavailable, match="validation evidence is stale"
            ):
                query_sales_summary(
                    session,
                    mode=DataMode.HISTORICAL,
                    scope=scope,
                    start=start,
                    end=end,
                    policy=policy,
                    coverage=coverage,
                )
            source.selection_review = original_review
            session.flush()
            # Independently aggregate the published fixture in SQL, excluding freight.
            independent_gmv, independent_orders = session.execute(
                select(
                    func.sum(OrderItem.price * OrderItem.quantity),
                    func.count(func.distinct(Order.id)),
                )
                .join(Order, OrderItem.order_id == Order.id)
                .where(
                    Order.id == order_id,
                    OrderItem.id == item_id,
                    Order.status == "delivered",
                    Order.placed_at >= start,
                    Order.placed_at < end,
                    Order.currency == "BRL",
                    OrderItem.currency == "BRL",
                )
            ).one()
            assert result.gmv == independent_gmv
            assert result.eligible_order_count == independent_orders
            service_result = historical_sales_summary(
                session, dataset_version_id=version_id, start=start, end=end
            )
            assert service_result == result
            service_result = historical_sales_summary(
                session, dataset_version_id=version_id, start=start, end=end
            )
            assert service_result == result
            order = session.get(Order, order_id)
            misplaced = ProvenanceRecord(
                record_origin="HISTORICAL",
                dataset_version_id=version_id,
                ingestion_batch_id=product_batch.id,
                source_record_id="misplaced-order",
                mapping_version="fixture",
                transform_version="fixture",
            )
            session.add(misplaced)
            session.flush()
            extra_order = Order(
                id=uuid4(),
                provenance_id=misplaced.id,
                placed_at=start,
                status="delivered",
                currency="BRL",
            )
            session.add(extra_order)
            session.flush()
            with pytest.raises(SalesDataUnavailable, match="Order provenance"):
                query_sales_summary(
                    session,
                    mode=DataMode.HISTORICAL,
                    scope=scope,
                    start=start,
                    end=end,
                    policy=policy,
                    coverage=coverage,
                )
            session.delete(extra_order)
            session.flush()
            extra_item = OrderItem(
                id=uuid4(),
                provenance_id=misplaced.id,
                order_id=order_id,
                product_id=product_id,
                quantity=1,
                price=Decimal("1.00"),
                currency="BRL",
            )
            session.add(extra_item)
            session.flush()
            with pytest.raises(SalesDataUnavailable, match="currency or provenance"):
                query_sales_summary(
                    session,
                    mode=DataMode.HISTORICAL,
                    scope=scope,
                    start=start,
                    end=end,
                    policy=policy,
                    coverage=coverage,
                )
            session.delete(extra_item)
            session.flush()
            session.delete(misplaced)
            session.flush()
            order.currency = "INR"
            session.flush()
            with pytest.raises(SalesDataUnavailable, match="Order currency"):
                query_sales_summary(
                    session,
                    mode=DataMode.HISTORICAL,
                    scope=scope,
                    start=start,
                    end=end,
                    policy=policy,
                    coverage=coverage,
                )
            order.currency = "BRL"
            original_time = order.placed_at
            order.placed_at = None
            session.flush()
            with pytest.raises(SalesDataUnavailable, match="unverified timestamps"):
                query_sales_summary(
                    session,
                    mode=DataMode.HISTORICAL,
                    scope=scope,
                    start=start,
                    end=end,
                    policy=policy,
                    coverage=coverage,
                )
            order.placed_at = original_time
            session.flush()
            item = session.get(OrderItem, item_id)
            item.currency = "INR"
            session.flush()
            with pytest.raises(SalesDataUnavailable, match="currency or provenance"):
                query_sales_summary(
                    session,
                    mode=DataMode.HISTORICAL,
                    scope=scope,
                    start=start,
                    end=end,
                    policy=policy,
                    coverage=coverage,
                )
            item.currency = "BRL"
            session.flush()

            naive_order_id = uuid4()
            add_map("order", "naive-order", naive_order_id)
            session.flush()
            naive_batch, naive_dir = add_batch(
                FILES[0],
                [
                    {
                        "order_id": "naive-order",
                        "order_status": "delivered",
                        "order_purchase_timestamp": "2017-02-01 12:30:00",
                    }
                ],
            )
            source.selection_review = {
                key: value
                for key, value in source.selection_review.items()
                if key not in ("source_timezone", "source_timezone_evidence")
            }
            session.flush()
            with pytest.raises(PublicationError, match="no verified timezone"):
                validate_batch(session, naive_batch, naive_dir)
            assert session.get(Order, naive_order_id) is None
            assert naive_batch.status == "RUNNING"

            source.selection_review = {
                **source.selection_review,
                "source_timezone": "America/Sao_Paulo",
                "source_timezone_evidence": "fixture documentation",
            }
            session.flush()
            validate_batch(session, naive_batch, naive_dir)
            source.selection_review = {
                **source.selection_review,
                "source_timezone_evidence": "changed fixture documentation",
            }
            session.flush()
            with pytest.raises(PublicationError, match="stale"):
                publish_batch(session, naive_batch, naive_dir)
            source.selection_review = {
                **source.selection_review,
                "source_timezone_evidence": "fixture documentation",
            }
            session.flush()
            publish_batch(session, naive_batch, naive_dir)
            assert session.get(Order, naive_order_id).placed_at == datetime(
                2017, 2, 1, 14, 30, tzinfo=UTC
            )
            assert (
                session.get(Order, naive_order_id).source_placed_at
                == "2017-02-01 12:30:00"
            )

            # A second source key pointing at the same order cannot reuse a cached check.
            add_map("order", "other-order", order_id)
            add_map("payment", '["o1","2"]', uuid4())
            add_map("payment", '["other-order","1"]', uuid4())
            session.flush()
            bad_batch, bad_dir = add_batch(
                FILES[2],
                [
                    {
                        "order_id": "o1",
                        "payment_sequential": "2",
                        "payment_value": "1.00",
                    },
                    {
                        "order_id": "other-order",
                        "payment_sequential": "1",
                        "payment_value": "1.00",
                    },
                ],
            )
            with pytest.raises(PublicationError, match="Referenced record"):
                validate_batch(session, bad_batch, bad_dir)
            assert bad_batch.status == "RUNNING"
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(Payment)
                    .where(Payment.order_id == order_id)
                )
                == 1
            )
            session.rollback()
    finally:
        engine.dispose()
