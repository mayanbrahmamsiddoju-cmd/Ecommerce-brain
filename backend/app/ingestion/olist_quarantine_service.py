"""Record a reviewed, checksum-bound Olist time quarantine plan.

No canonical data or staging artifacts are changed. The caller owns the
transaction, including the audit event. Publication remains a separate step.
"""

import hashlib
import json
from collections import Counter
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models.ingestion import (
    DataQualityIssue,
    DatasetSource,
    DatasetVersion,
    IngestionBatch,
)
from app.ingestion.catalog import review_for_version
from app.ingestion.olist_acquisition import FILES, SOURCE_NAME
from app.ingestion.olist_quarantine_plan import StagedInput, plan_olist_quarantine


class QuarantineConflict(ValueError):
    """A source version or its quarantine plan is not safe to record."""


def record_olist_quarantine(
    session: Session, version_id: UUID, staging_root: Path, *, verify_only: bool = False
) -> dict:
    """Persist deterministic issue references and metadata, or verify a retry.

    The selected version must have reviewed timezone metadata. All four batches
    must be intact staged batches. Repeated calls are idempotent only when the
    plan and its issue rows still match exactly.
    """
    version = session.get(DatasetVersion, version_id)
    if version is None:
        raise QuarantineConflict("Dataset version not found")
    source = session.scalar(
        select(DatasetSource)
        .where(DatasetSource.id == version.source_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if source is None or source.name != SOURCE_NAME or source.currency != "BRL":
        raise QuarantineConflict("Unsupported source")
    review = review_for_version(source.selection_review, str(version_id)) or {}
    timezone = review.get("source_timezone")
    evidence = review.get("source_timezone_evidence")
    if (
        review.get("status") != "SELECTED"
        or not isinstance(timezone, str)
        or not timezone.strip()
        or not isinstance(evidence, str)
        or not evidence.strip()
    ):
        raise QuarantineConflict("Reviewed source timezone is required")

    candidates = session.scalars(
        select(IngestionBatch)
        .where(IngestionBatch.dataset_version_id == version_id)
        .order_by(IngestionBatch.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    batches: dict[str, IngestionBatch] = {}
    inputs: dict[str, StagedInput] = {}
    for batch in candidates:
        summary = batch.validation_summary
        name = summary.get("request", {}).get("file_name")
        if name not in FILES:
            continue
        if (
            name in batches
            or batch.status not in ("RUNNING", "VALIDATED", "PUBLISHED")
            or summary.get("staging_completed") is not True
            or batch.rows_rejected != 0
            or batch.rows_read != batch.rows_accepted
        ):
            raise QuarantineConflict("Expected one complete staged batch per file")
        hashes = summary.get("artifact_sha256")
        if not isinstance(hashes, dict):
            raise QuarantineConflict("Staged artifact checksums are missing")
        batches[name] = batch
        inputs[name] = StagedInput(batch.id, hashes, batch.rows_accepted)
    if set(batches) != set(FILES):
        raise QuarantineConflict("Expected one complete staged batch per file")

    plan = plan_olist_quarantine(staging_root, inputs, source_timezone=timezone)
    exclusions = {name: [] for name in FILES}
    for row in plan.excluded:
        exclusions[row.file_name].append((row.source_end_line, row.reason))
    plan_data = {
        "version": "olist-time-quarantine-v1",
        "dataset_version_id": str(version_id),
        "source_timezone": timezone,
        "source_timezone_evidence": evidence,
        "batches": {
            name: {
                "id": str(batches[name].id),
                "artifact_sha256": inputs[name].artifact_sha256,
                "rows": inputs[name].expected_rows,
                "excluded": exclusions[name],
            }
            for name in FILES
        },
    }
    digest = hashlib.sha256(
        json.dumps(
            plan_data, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
    ).hexdigest()
    changed = False
    for name, batch in batches.items():
        expected = sorted(exclusions[name])
        metadata = {
            "plan_sha256": digest,
            "source_timezone": timezone,
            "source_timezone_evidence": evidence,
            "rows_excluded": len(expected),
            "reason_counts": dict(Counter(reason for _, reason in expected)),
        }
        prior = batch.validation_summary.get("time_quarantine")
        issues = session.scalars(
            select(DataQualityIssue).where(
                DataQualityIssue.batch_id == batch.id,
                DataQualityIssue.rule_code.in_(
                    ("AMBIGUOUS_OR_NONEXISTENT_TIME", "PARENT_ORDER_TIME_UNRESOLVED")
                ),
            )
        ).all()
        existing = sorted((issue.source_row, issue.rule_code) for issue in issues)
        if prior is not None:
            if (
                prior != metadata
                or existing != expected
                or any(issue.details != {"plan_sha256": digest} for issue in issues)
            ):
                raise QuarantineConflict(
                    "Recorded quarantine plan or issues do not match"
                )
            continue
        if verify_only or batch.status != "RUNNING":
            raise QuarantineConflict("Quarantine plan is not fully recorded")
        if issues:
            raise QuarantineConflict("Untracked time quarantine issues already exist")
        for line, reason in expected:
            session.add(
                DataQualityIssue(
                    batch_id=batch.id,
                    severity="ERROR",
                    rule_code=reason,
                    source_row=line,
                    details={"plan_sha256": digest},
                    resolution_status="OPEN",
                )
            )
        batch.validation_summary = {
            **batch.validation_summary,
            "time_quarantine": metadata,
        }
        changed = True
    session.flush()
    return {
        "dataset_version_id": str(version_id),
        "plan_sha256": digest,
        "excluded_counts": {name: len(exclusions[name]) for name in FILES},
        **(
            {
                "excluded_lines": {
                    name: [line for line, _ in exclusions[name]] for name in FILES
                }
            }
            if verify_only
            else {}
        ),
        "created": changed,
    }
