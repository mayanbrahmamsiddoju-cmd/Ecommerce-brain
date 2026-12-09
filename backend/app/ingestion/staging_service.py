"""Connect reviewed dataset versions to CSV staging and batch tracking.

The caller owns the database transaction and must commit both successful and
failed staging results. Staging writes files outside PostgreSQL; a rollback or
commit failure can leave a batch directory that requires operator reconciliation.
No curated business records are published by this module.
"""

import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models.ingestion import DataQualityIssue, DatasetSource, DatasetVersion, IngestionBatch
from app.ingestion.catalog import DatasetSelection, SelectionStatus
from app.ingestion.pipeline import BatchStatus
from app.ingestion.staging import StagingError, stage_csv


class StagingBatchConflict(ValueError):
    """A batch ID is already in use or its prior state cannot be resumed."""


def stage_registered_csv(
    session: Session,
    *,
    batch_id: UUID,
    dataset_version_id: UUID,
    raw_version_dir: Path,
    staging_root: Path,
    file_name: str,
    required_columns: tuple[str, ...],
    key_columns: tuple[str, ...],
    mapping_version: str,
    transform_version: str,
) -> IngestionBatch:
    """Stage one registered CSV and persist its batch and quality issues.

    An identical completed staging attempt returns its existing batch. A failed
    attempt requires a new batch ID. Successful staging is not canonical
    validation: batches without rejected rows remain RUNNING until subsequent
    validation and publication have been implemented.
    """
    if not mapping_version.strip() or not transform_version.strip():
        raise ValueError("Mapping and transformation versions are required")
    if len(mapping_version) > 100 or len(transform_version) > 100:
        raise ValueError("Mapping and transformation versions are too long")

    version = session.get(DatasetVersion, dataset_version_id)
    if version is None:
        raise ValueError("Dataset version not found")
    # Serialize batch creation and review against changes to this source.
    source = session.scalar(
        select(DatasetSource).where(DatasetSource.id == version.source_id).with_for_update()
    )
    if source is None:
        raise ValueError("Dataset source not found")
    selection = DatasetSelection.model_validate(
        {**source.selection_review, "manifest": version.file_manifest}
    )
    if selection.status != SelectionStatus.SELECTED:
        raise ValueError("Dataset source is not selected for staging")

    request = {
        "file_name": file_name,
        "required_columns": list(required_columns),
        "key_columns": list(key_columns),
    }
    existing = session.get(IngestionBatch, batch_id)
    if existing is not None:
        if (
            existing.dataset_version_id != dataset_version_id
            or existing.mapping_version != mapping_version
            or existing.transform_version != transform_version
            or existing.validation_summary.get("request") != request
        ):
            raise StagingBatchConflict("Batch ID is associated with a different request")
        if existing.validation_summary.get("staging_completed") is True:
            return existing
        raise StagingBatchConflict("Batch cannot be resumed; use a new batch ID")

    batch = IngestionBatch(
        id=batch_id,
        dataset_version_id=dataset_version_id,
        status=BatchStatus.RUNNING.value,
        started_at=datetime.now(UTC),
        rows_read=0,
        rows_accepted=0,
        rows_rejected=0,
        mapping_version=mapping_version,
        transform_version=transform_version,
        validation_summary={"request": request, "staging_completed": False},
    )
    session.add(batch)
    session.flush()

    try:
        staged = stage_csv(
            selection,
            raw_version_dir,
            file_name,
            staging_root,
            batch_id,
            required_columns=required_columns,
            key_columns=key_columns,
        )
    except StagingError:
        # Record only a safe category; paths and source contents are not logged.
        batch.status = BatchStatus.FAILED.value
        batch.completed_at = datetime.now(UTC)
        batch.validation_summary = {
            "request": request,
            "staging_completed": False,
            "error": "STAGING_FAILED",
        }
        session.flush()
        return batch

    counts: Counter[str] = Counter()
    with (staged.directory / "quarantine.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            record = json.loads(line)
            reason = record["reason"]
            counts[reason] += 1
            session.add(
                DataQualityIssue(
                    batch_id=batch_id,
                    severity="ERROR",
                    rule_code=reason,
                    source_row=record["source_end_line"],
                    details={},
                    resolution_status="OPEN",
                )
            )

    batch.rows_read = staged.rows_read
    batch.rows_accepted = staged.rows_accepted
    batch.rows_rejected = staged.rows_rejected
    batch.validation_summary = {
        "request": request,
        "staging_completed": True,
        "issue_counts": dict(counts),
    }
    if staged.rows_rejected:
        batch.status = BatchStatus.QUARANTINED.value
        batch.completed_at = datetime.now(UTC)
        batch.error_report_location = str(staged.directory / "quarantine.jsonl")
    session.flush()
    return batch
