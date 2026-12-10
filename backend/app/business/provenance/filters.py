"""SQL predicates for selecting business records with verified provenance."""

from uuid import UUID

from sqlalchemy import and_, exists, select
from sqlalchemy.sql.elements import ColumnElement

from app.business.metrics.sales import (
    DataMode,
    MetricScope,
    RecordOrigin,
    validate_mode_scope,
)
from app.database.models.ingestion import DatasetSource, DatasetVersion, IngestionBatch
from app.database.models.lineage import ProvenanceRecord


def scoped_business_records(
    provenance_id: ColumnElement,
    currency: ColumnElement,
    *,
    mode: DataMode,
    scope: MetricScope,
    simulation_run_id: UUID | None = None,
) -> ColumnElement[bool]:
    """Restrict a business query to one origin, dataset or run, and currency.

    Historical records must come from a published batch belonging to the scoped
    dataset version, whose registered source currency matches the record. The
    caller must separately establish time coverage and validate the domain data.
    In combined mode, call this once for each scope and report results separately.
    """
    validate_mode_scope(mode, scope, simulation_run_id)
    conditions = [
        ProvenanceRecord.id == provenance_id,
        ProvenanceRecord.record_origin == scope.origin.value,
        currency == scope.currency,
    ]
    if scope.origin == RecordOrigin.HISTORICAL:
        conditions.extend(
            (
                ProvenanceRecord.dataset_version_id == scope.dataset_version_id,
                ProvenanceRecord.simulation_run_id.is_(None),
                exists(
                    select(1)
                    .select_from(IngestionBatch)
                    .join(
                        DatasetVersion,
                        DatasetVersion.id == IngestionBatch.dataset_version_id,
                    )
                    .join(DatasetSource, DatasetSource.id == DatasetVersion.source_id)
                    .where(
                        IngestionBatch.id == ProvenanceRecord.ingestion_batch_id,
                        IngestionBatch.dataset_version_id
                        == ProvenanceRecord.dataset_version_id,
                        IngestionBatch.status == "PUBLISHED",
                        DatasetSource.currency == scope.currency,
                    )
                ),
            )
        )
    else:
        conditions.extend(
            (
                ProvenanceRecord.simulation_run_id == scope.simulation_run_id,
                ProvenanceRecord.dataset_version_id.is_(None),
                ProvenanceRecord.ingestion_batch_id.is_(None),
            )
        )
    return exists(select(1).select_from(ProvenanceRecord).where(and_(*conditions)))
