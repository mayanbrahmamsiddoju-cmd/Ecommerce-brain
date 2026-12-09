"""Persist quarantined batch summaries and non-sensitive quality issues."""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.database.models.ingestion import DataQualityIssue, IngestionBatch
from app.ingestion.pipeline import BatchStatus, IngestionBatchResult


@dataclass(frozen=True, slots=True)
class QualityIssue:
    severity: str
    rule_code: str
    source_row: int | None = None
    source_key: str | None = None


def quarantine_batch(
    session: Session,
    result: IngestionBatchResult,
    issues: tuple[QualityIssue, ...],
    *,
    error_report_location: str | None = None,
) -> IngestionBatch:
    """Stage a failed batch and issues together; the caller commits or rolls back.

    Duplicate batch IDs are rejected. The caller should retrieve the original
    batch rather than attempting to replace its results on retry. Raw row values
    must not be supplied as issue metadata.
    """
    if result.status != BatchStatus.QUARANTINED or result.completed_at is None:
        raise ValueError("A completed quarantined batch is required")
    if session.get(IngestionBatch, result.batch_id) is not None:
        raise ValueError("Batch ID already exists")
    if any(not issue.severity.strip() or not issue.rule_code.strip() for issue in issues):
        raise ValueError("Each issue needs a severity and rule code")
    if any(issue.source_row is not None and issue.source_row < 1 for issue in issues):
        raise ValueError("Source row numbers must be positive")
    batch = IngestionBatch(
        id=result.batch_id,
        dataset_version_id=result.source_version_id,
        status=result.status.value,
        started_at=result.started_at,
        completed_at=result.completed_at,
        rows_read=result.rows_read,
        rows_accepted=result.rows_accepted,
        rows_rejected=result.rows_rejected,
        mapping_version=result.mapping_version,
        transform_version=result.transform_version,
        validation_summary=result.validation_counts,
        error_report_location=error_report_location,
    )
    session.add(batch)
    session.flush()
    for issue in issues:
        session.add(
            DataQualityIssue(
                batch_id=batch.id,
                severity=issue.severity,
                rule_code=issue.rule_code,
                source_row=issue.source_row,
                source_key=issue.source_key,
                details={},
                resolution_status="OPEN",
            )
        )
    session.flush()
    return batch
