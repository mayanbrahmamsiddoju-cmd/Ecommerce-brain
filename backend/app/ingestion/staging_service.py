"""Connect reviewed dataset versions to CSV staging and batch tracking.

The caller owns the database transaction and must commit both successful and
failed staging results. A retry can reconcile an orphaned directory by
regenerating and comparing it against checksum-verified source data.
No curated business records are published by this module.
"""

import hashlib
import json
import tempfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.database.models.ingestion import (
    DataQualityIssue,
    DatasetSource,
    DatasetVersion,
    IngestionBatch,
)
from app.ingestion.catalog import DatasetSelection, SelectionStatus, review_for_version
from app.ingestion.pipeline import BatchStatus
from app.ingestion.raw_verification import VerificationStatus, verify_raw_files
from app.ingestion.staging import StagingError, StagingResult, stage_csv


class StagingBatchConflict(ValueError):
    """A batch ID is already in use or its prior state cannot be resumed."""


_ARTIFACT_NAMES = ("manifest.json", "staged.jsonl", "quarantine.jsonl")


def _artifact_hashes(staging_root: Path, batch_id: UUID) -> dict[str, str]:
    """Hash completed batch artifacts without following links out of the batch."""
    root = staging_root.resolve()
    batch_dir = root / str(batch_id)
    if batch_dir.is_symlink() or batch_dir.resolve().parent != root:
        raise StagingBatchConflict("Staging directory is unsafe")
    hashes = {}
    try:
        for name in _ARTIFACT_NAMES:
            path = batch_dir / name
            if path.is_symlink() or not path.is_file():
                raise StagingBatchConflict("Staging artifacts are unavailable")
            with path.open("rb") as stream:
                hashes[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    except OSError as exc:
        raise StagingBatchConflict("Staging artifacts are unavailable") from exc
    return hashes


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
    nonnegative_decimal_columns: tuple[str, ...] = (),
    timestamp_columns: tuple[str, ...] = (),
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
        select(DatasetSource)
        .where(DatasetSource.id == version.source_id)
        .with_for_update()
    )
    if source is None:
        raise ValueError("Dataset source not found")
    review = review_for_version(source.selection_review, str(version.id))
    if review is None:
        raise ValueError("Dataset version requires its own review")
    selection = DatasetSelection.model_validate(
        {**review, "manifest": version.file_manifest}
    )
    if selection.status != SelectionStatus.SELECTED:
        raise ValueError("Dataset source is not selected for staging")

    request = {
        "file_name": file_name,
        "required_columns": list(required_columns),
        "key_columns": list(key_columns),
    }
    if nonnegative_decimal_columns:
        request["nonnegative_decimal_columns"] = list(nonnegative_decimal_columns)
    if timestamp_columns:
        request["timestamp_columns"] = list(timestamp_columns)
    # Source locks do not protect a batch ID reused across different sources.
    # A transaction-scoped advisory lock serializes that check across the catalog.
    lock_key = int.from_bytes(
        hashlib.sha256(batch_id.bytes).digest()[:8], "big", signed=True
    )
    session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock_key})
    existing = session.get(IngestionBatch, batch_id)
    if existing is not None:
        if (
            existing.dataset_version_id != dataset_version_id
            or existing.mapping_version != mapping_version
            or existing.transform_version != transform_version
            or existing.validation_summary.get("request") != request
        ):
            raise StagingBatchConflict(
                "Batch ID is associated with a different request"
            )
        if existing.validation_summary.get("staging_completed") is True:
            expected_hashes = existing.validation_summary.get("artifact_sha256")
            if (
                not isinstance(expected_hashes, dict)
                or _artifact_hashes(staging_root, batch_id) != expected_hashes
            ):
                raise StagingBatchConflict("Staging artifacts cannot be verified")
            entries = tuple(
                item for item in selection.manifest.files if item.path == file_name
            )
            if len(entries) != 1:
                raise StagingBatchConflict("Raw source cannot be verified")
            file_manifest = selection.manifest.model_copy(update={"files": entries})
            results = verify_raw_files(file_manifest, raw_version_dir)
            if results[0].status != VerificationStatus.VERIFIED:
                raise StagingBatchConflict("Raw source cannot be verified")
            return existing
        raise StagingBatchConflict("Batch cannot be resumed; use a new batch ID")

    # Orphaned output is reconciled only by regenerating it from verified raw data.
    target = staging_root.resolve() / str(batch_id)
    orphan_exists = target.exists() or target.is_symlink()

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
        options = {
            "required_columns": required_columns,
            "key_columns": key_columns,
            "mapping_version": mapping_version,
            "transform_version": transform_version,
            "dataset_version_id": dataset_version_id,
            "nonnegative_decimal_columns": nonnegative_decimal_columns,
            "timestamp_columns": timestamp_columns,
        }
        if orphan_exists:
            original_hashes = _artifact_hashes(staging_root, batch_id)
            with tempfile.TemporaryDirectory(
                prefix=".reconcile-", dir=staging_root
            ) as temp:
                regenerated = stage_csv(
                    selection,
                    raw_version_dir,
                    file_name,
                    Path(temp),
                    batch_id,
                    **options,
                )
                if _artifact_hashes(Path(temp), batch_id) != original_hashes:
                    raise StagingBatchConflict(
                        "Untracked staging artifacts do not match source"
                    )
                staged = StagingResult(
                    batch_id,
                    target,
                    regenerated.rows_read,
                    regenerated.rows_accepted,
                    regenerated.rows_rejected,
                )
        else:
            staged = stage_csv(
                selection, raw_version_dir, file_name, staging_root, batch_id, **options
            )
    except StagingError:
        if orphan_exists:
            raise StagingBatchConflict(
                "Untracked staging artifacts cannot be verified"
            ) from None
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
        "artifact_sha256": _artifact_hashes(staging_root, batch_id),
    }
    if staged.rows_rejected:
        batch.status = BatchStatus.QUARANTINED.value
        batch.completed_at = datetime.now(UTC)
        batch.error_report_location = str(staged.directory / "quarantine.jsonl")
    session.flush()
    return batch
