"""Transaction-owned review of source-to-canonical identity mappings."""

from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.permissions import Role
from app.database.models.audit_event import AuditEvent
from app.database.models.ingestion import DatasetSource
from app.database.models.lineage import SourceEntityMap
from app.database.models.user import User


class MappingMethod(StrEnum):
    SOURCE_PRIMARY_KEY = "SOURCE_PRIMARY_KEY"
    DOCUMENTED_FOREIGN_KEY = "DOCUMENTED_FOREIGN_KEY"
    REVIEWED_DETERMINISTIC = "REVIEWED_DETERMINISTIC"


class MappingDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    source_entity_type: str = Field(min_length=1, max_length=100)
    source_record_id: str = Field(min_length=1, max_length=1000)
    canonical_entity_type: str = Field(min_length=1, max_length=100)
    canonical_entity_id: UUID
    mapping_method: MappingMethod

    @field_validator("source_entity_type", "source_record_id", "canonical_entity_type")
    @classmethod
    def reject_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Mapping identifiers must not be blank")
        return value


class MappingConflict(ValueError):
    """A source identity is already assigned or reviewed."""


def register_pending_mapping(
    session: Session, dataset_source_id: UUID, decision: MappingDecision
) -> SourceEntityMap:
    """Stage a mapping for review and return identical prior registrations."""
    source = session.scalar(
        select(DatasetSource)
        .where(DatasetSource.id == dataset_source_id)
        .with_for_update()
    )
    if source is None:
        raise ValueError("Dataset source not found")
    existing = session.scalar(
        select(SourceEntityMap).where(
            SourceEntityMap.dataset_source_id == dataset_source_id,
            SourceEntityMap.source_entity_type == decision.source_entity_type,
            SourceEntityMap.source_record_id == decision.source_record_id,
        )
    )
    if existing is not None:
        if (
            existing.canonical_entity_type != decision.canonical_entity_type
            or existing.canonical_entity_id != decision.canonical_entity_id
            or existing.mapping_method != decision.mapping_method.value
        ):
            raise MappingConflict("Source identity already has a different mapping")
        return existing
    mapping = SourceEntityMap(
        dataset_source_id=dataset_source_id,
        source_entity_type=decision.source_entity_type,
        source_record_id=decision.source_record_id,
        canonical_entity_type=decision.canonical_entity_type,
        canonical_entity_id=decision.canonical_entity_id,
        mapping_method=decision.mapping_method.value,
        review_status="PENDING_REVIEW",
    )
    session.add(mapping)
    session.flush()
    return mapping


def review_mapping(
    session: Session,
    mapping_id: UUID,
    *,
    reviewer_id: UUID,
    approved: bool,
    evidence: str,
    request_id: str,
) -> SourceEntityMap:
    """Record a decision and audit event atomically in the caller's transaction."""
    if not evidence.strip() or len(evidence) > 4000:
        raise ValueError(
            "Review evidence is required and must not exceed 4000 characters"
        )
    reviewer = session.scalar(
        select(User).where(User.id == reviewer_id).with_for_update()
    )
    if reviewer is None or not reviewer.is_active or reviewer.role != Role.ADMIN:
        raise PermissionError("An active administrator must review mappings")
    source_id = session.scalar(
        select(SourceEntityMap.dataset_source_id).where(
            SourceEntityMap.id == mapping_id
        )
    )
    if source_id is None:
        raise ValueError("Mapping not found")
    source = session.scalar(
        select(DatasetSource).where(DatasetSource.id == source_id).with_for_update()
    )
    mapping = session.scalar(
        select(SourceEntityMap)
        .where(SourceEntityMap.id == mapping_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if source is None or mapping is None or mapping.dataset_source_id != source_id:
        raise ValueError("Mapping not found")
    if mapping.review_status != "PENDING_REVIEW":
        raise MappingConflict("Mapping has already been reviewed")
    mapping.review_status = "APPROVED" if approved else "REJECTED"
    mapping.review_evidence = evidence.strip()
    mapping.reviewed_by = reviewer_id
    mapping.reviewed_at = datetime.now(UTC)
    session.add(
        AuditEvent(
            actor_id=reviewer_id,
            action="SOURCE_MAPPING_REVIEWED",
            resource_type="SOURCE_ENTITY_MAP",
            resource_id=mapping_id,
            request_id=request_id,
            after_data={"review_status": mapping.review_status},
        )
    )
    session.flush()
    return mapping
