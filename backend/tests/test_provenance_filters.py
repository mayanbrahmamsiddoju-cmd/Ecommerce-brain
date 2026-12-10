from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import (
    Column,
    MetaData,
    String,
    Table,
    Uuid,
    create_engine,
    insert,
    select,
)
from sqlalchemy.orm import Session

from app.business.metrics.sales import DataMode, MetricScope, RecordOrigin
from app.business.provenance.filters import scoped_business_records
from app.database.models.ingestion import DatasetSource, DatasetVersion, IngestionBatch
from app.database.models.lineage import ProvenanceRecord


def test_historical_scope_excludes_unpublished_other_currency_and_other_source():
    engine = create_engine("sqlite://")
    for model in (DatasetSource, DatasetVersion, IngestionBatch, ProvenanceRecord):
        model.__table__.create(engine)
    facts = Table(
        "facts",
        MetaData(),
        Column("id", Uuid, primary_key=True),
        Column("provenance_id", Uuid, nullable=False),
        Column("currency", String(3)),
    )
    facts.create(engine)
    now = datetime.now(UTC)
    source_id, version_id, published_id, pending_id = (uuid4() for _ in range(4))
    good_id, pending_prov_id = uuid4(), uuid4()
    with Session(engine) as session:
        session.add(
            DatasetSource(
                id=source_id,
                name="source",
                publisher="publisher",
                source_url="url",
                domain="sales",
                license_name="license",
                license_url="url",
                attribution="attribution",
                usage_restrictions="none",
                geography="Brazil",
                currency="BRL",
                selection_review={},
            )
        )
        session.flush()
        session.add(
            DatasetVersion(
                id=version_id,
                source_id=source_id,
                version_label="v1",
                checksum="a" * 64,
                file_manifest={},
                retrieved_at=now,
            )
        )
        session.flush()
        for batch_id, status in ((published_id, "PUBLISHED"), (pending_id, "RUNNING")):
            session.add(
                IngestionBatch(
                    id=batch_id,
                    dataset_version_id=version_id,
                    status=status,
                    started_at=now,
                    rows_read=0,
                    rows_accepted=0,
                    rows_rejected=0,
                    mapping_version="v1",
                    transform_version="v1",
                    validation_summary={},
                )
            )
        session.flush()
        for prov_id, batch_id in (
            (good_id, published_id),
            (pending_prov_id, pending_id),
        ):
            session.add(
                ProvenanceRecord(
                    id=prov_id,
                    record_origin="HISTORICAL",
                    dataset_version_id=version_id,
                    ingestion_batch_id=batch_id,
                    source_record_id=str(prov_id),
                    mapping_version="v1",
                    transform_version="v1",
                )
            )
        session.flush()
        expected = uuid4()
        session.execute(
            insert(facts),
            [
                {"id": expected, "provenance_id": good_id, "currency": "BRL"},
                {"id": uuid4(), "provenance_id": good_id, "currency": "INR"},
                {"id": uuid4(), "provenance_id": pending_prov_id, "currency": "BRL"},
            ],
        )
        scope = MetricScope(
            RecordOrigin.HISTORICAL, "BRL", dataset_version_id=version_id
        )
        predicate = scoped_business_records(
            facts.c.provenance_id,
            facts.c.currency,
            mode=DataMode.HISTORICAL,
            scope=scope,
        )
        assert session.scalars(select(facts.c.id).where(predicate)).all() == [expected]
        with pytest.raises(ValueError):
            scoped_business_records(
                facts.c.provenance_id,
                facts.c.currency,
                mode=DataMode.SIMULATED,
                scope=scope,
                simulation_run_id=uuid4(),
            )
    engine.dispose()


def test_simulated_scope_is_bound_to_run():
    engine = create_engine("sqlite://")
    ProvenanceRecord.__table__.create(engine)
    facts = Table(
        "facts",
        MetaData(),
        Column("id", Uuid, primary_key=True),
        Column("provenance_id", Uuid),
        Column("currency", String(3)),
    )
    facts.create(engine)
    run, other_run, p1, p2, expected = (uuid4() for _ in range(5))
    with Session(engine) as session:
        for prov_id, run_id in ((p1, run), (p2, other_run)):
            session.add(
                ProvenanceRecord(
                    id=prov_id,
                    record_origin="SIMULATED",
                    simulation_run_id=run_id,
                    scenario_id=uuid4(),
                    generator_version="v1",
                    seed=1,
                    mapping_version="v1",
                    transform_version="v1",
                )
            )
        session.flush()
        session.execute(
            insert(facts),
            [
                {"id": expected, "provenance_id": p1, "currency": "INR"},
                {"id": uuid4(), "provenance_id": p2, "currency": "INR"},
            ],
        )
        scope = MetricScope(RecordOrigin.SIMULATED, "INR", simulation_run_id=run)
        predicate = scoped_business_records(
            facts.c.provenance_id,
            facts.c.currency,
            mode=DataMode.COMBINED,
            scope=scope,
            simulation_run_id=run,
        )
        assert session.scalars(select(facts.c.id).where(predicate)).all() == [expected]
        with pytest.raises(ValueError):
            scoped_business_records(
                facts.c.provenance_id,
                facts.c.currency,
                mode=DataMode.COMBINED,
                scope=scope,
                simulation_run_id=other_run,
            )
    engine.dispose()
