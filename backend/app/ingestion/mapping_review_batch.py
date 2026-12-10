"""Review deterministic Olist source-key mappings for one staged batch."""

import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid5

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.permissions import Role
from app.database.models.audit_event import AuditEvent
from app.database.models.ingestion import DatasetVersion, IngestionBatch
from app.database.models.lineage import SourceEntityMap
from app.database.models.user import User
from app.ingestion.mapping_batch import (
    _KEYS,
    MappingBatchError,
    create_pending_source_mappings,
)
from app.ingestion.staging_service import _artifact_hashes


def review_source_key_batch(
    session: Session,
    batch_id: UUID,
    staging_directory: Path,
    *,
    reviewer_id: UUID,
    evidence: str,
    staged_sha256: str,
    request_id: str,
) -> tuple[int, int]:
    """Approve verified source-key identities; caller commits or rolls back.

    This does not approve cross-source links or canonical publication. A review
    of any conflicting or rejected mapping aborts the entire operation.
    """
    if not evidence.strip() or len(evidence) > 4000:
        raise MappingBatchError("Review evidence is required")
    reviewer = session.scalar(
        select(User).where(User.id == reviewer_id).with_for_update()
    )
    if reviewer is None or not reviewer.is_active or reviewer.role != Role.ADMIN:
        raise PermissionError("An active administrator must review mappings")
    with session.begin_nested():
        count, _ = create_pending_source_mappings(session, batch_id, staging_directory)
        batch = session.get(IngestionBatch, batch_id)
        version = session.get(DatasetVersion, batch.dataset_version_id)
        hashes = batch.validation_summary.get("artifact_sha256", {})
        if not isinstance(hashes, dict) or hashes.get("staged.jsonl") != staged_sha256:
            raise MappingBatchError("Review digest does not match staged artifact")
        entity_type, columns = _KEYS[batch.validation_summary["request"]["file_name"]]
        reviewed_at = datetime.now(UTC)
        approved = 0
        keys: list[str] = []

        def review_chunk() -> None:
            nonlocal approved
            if not keys:
                return
            mappings = session.scalars(
                select(SourceEntityMap)
                .where(
                    SourceEntityMap.dataset_source_id == version.source_id,
                    SourceEntityMap.source_entity_type == entity_type,
                    SourceEntityMap.source_record_id.in_(keys),
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            ).all()
            if len(mappings) != len(keys):
                raise MappingBatchError("Mapping proposals are incomplete")
            for mapping in mappings:
                identity = json.dumps(
                    [entity_type, mapping.source_record_id],
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                if (
                    mapping.canonical_entity_type != entity_type
                    or mapping.canonical_entity_id != uuid5(version.source_id, identity)
                    or mapping.mapping_method != "SOURCE_PRIMARY_KEY"
                    or mapping.review_status not in ("PENDING_REVIEW", "APPROVED")
                ):
                    raise MappingBatchError(
                        "Existing mapping conflicts with reviewed source key"
                    )
                if mapping.review_status == "PENDING_REVIEW":
                    mapping.review_status = "APPROVED"
                    mapping.review_evidence = evidence.strip()
                    mapping.reviewed_by = reviewer_id
                    mapping.reviewed_at = reviewed_at
                    approved += 1
            session.flush()
            keys.clear()

        try:
            with (staging_directory / "staged.jsonl").open(encoding="utf-8") as stream:
                for line in stream:
                    values = json.loads(line)["values"]
                    parts = [values[column] for column in columns]
                    keys.append(
                        parts[0]
                        if len(parts) == 1
                        else json.dumps(
                            parts, ensure_ascii=False, separators=(",", ":")
                        )
                    )
                    if len(keys) >= 500:
                        review_chunk()
            review_chunk()
        except (KeyError, TypeError, json.JSONDecodeError) as exc:
            raise MappingBatchError("Malformed staging artifact") from exc
        if _artifact_hashes(staging_directory.parent, batch_id) != hashes:
            raise MappingBatchError("Staging artifacts changed during review")
        if approved:
            session.add(
                AuditEvent(
                    actor_id=reviewer_id,
                    action="SOURCE_MAPPING_BATCH_REVIEWED",
                    resource_type="INGESTION_BATCH",
                    resource_id=batch_id,
                    request_id=request_id,
                    after_data={
                        "approved": approved,
                        "examined": count,
                        "staged_sha256": staged_sha256,
                        "evidence": evidence.strip(),
                    },
                )
            )
            session.flush()
    return count, approved
