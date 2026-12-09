"""Administrative review of source identity mappings.

These endpoints record decisions only; they do not publish canonical records.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.api.v1.ingestion import _check_admin
from app.config import ConfigurationError
from app.core.exceptions import ApiError
from app.core.permissions import Permission
from app.database.models.audit_event import AuditEvent
from app.database.models.ingestion import DatasetSource
from app.database.models.lineage import SourceEntityMap
from app.database.session import get_session
from app.dependencies import AuthenticatedUser, require_permission
from app.ingestion.entity_mapping import (
    MappingConflict,
    MappingDecision,
    register_pending_mapping,
    review_mapping,
)

router = APIRouter(prefix="/api/v1/ingestion", tags=["ingestion"])
Admin = Annotated[
    AuthenticatedUser, Depends(require_permission(Permission.MANAGE_INGESTION))
]


class MappingView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    dataset_source_id: UUID
    source_entity_type: str
    source_record_id: str
    canonical_entity_type: str
    canonical_entity_id: UUID
    mapping_method: str
    review_status: str
    review_evidence: str | None
    reviewed_by: UUID | None


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approved: bool
    evidence: str = Field(min_length=1, max_length=4000)

    @field_validator("evidence")
    @classmethod
    def evidence_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Review evidence is required")
        return value


@router.post("/sources/{source_id}/mappings", response_model=MappingView)
def create_mapping(
    source_id: UUID, body: MappingDecision, request: Request, admin: Admin
) -> MappingView:
    try:
        with get_session() as session:
            _check_admin(session, admin)
            if session.get(DatasetSource, source_id) is None:
                raise ApiError(404, "RESOURCE_NOT_FOUND", "Dataset source not found.")
            mapping = register_pending_mapping(session, source_id, body)
            session.add(
                AuditEvent(
                    actor_id=admin.id,
                    action="SOURCE_MAPPING_REGISTERED",
                    resource_type="SOURCE_ENTITY_MAP",
                    resource_id=mapping.id,
                    request_id=request.state.request_id,
                    after_data={"review_status": mapping.review_status},
                )
            )
            result = MappingView.model_validate(mapping)
            session.commit()
            return result
    except MappingConflict:
        raise ApiError(
            409, "CONFLICT", "Source mapping conflicts with an existing mapping."
        ) from None
    except (ConfigurationError, SQLAlchemyError):
        raise ApiError(
            503, "DEPENDENCY_UNAVAILABLE", "The service is not ready."
        ) from None


@router.get("/sources/{source_id}/mappings")
def list_mappings(
    source_id: UUID,
    admin: Admin,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict:
    try:
        with get_session() as session:
            _check_admin(session, admin)
            if session.get(DatasetSource, source_id) is None:
                raise ApiError(404, "RESOURCE_NOT_FOUND", "Dataset source not found.")
            mappings = session.scalars(
                select(SourceEntityMap)
                .where(SourceEntityMap.dataset_source_id == source_id)
                .order_by(SourceEntityMap.id)
                .offset(offset)
                .limit(limit + 1)
            ).all()
            return {
                "items": [
                    MappingView.model_validate(item) for item in mappings[:limit]
                ],
                "next_offset": offset + limit if len(mappings) > limit else None,
            }
    except (ConfigurationError, SQLAlchemyError):
        raise ApiError(
            503, "DEPENDENCY_UNAVAILABLE", "The service is not ready."
        ) from None


@router.post("/mappings/{mapping_id}/review", response_model=MappingView)
def decide_mapping(
    mapping_id: UUID, body: ReviewRequest, request: Request, admin: Admin
) -> MappingView:
    try:
        with get_session() as session:
            _check_admin(session, admin)
            if session.get(SourceEntityMap, mapping_id) is None:
                raise ApiError(404, "RESOURCE_NOT_FOUND", "Source mapping not found.")
            mapping = review_mapping(
                session,
                mapping_id,
                reviewer_id=admin.id,
                approved=body.approved,
                evidence=body.evidence,
                request_id=request.state.request_id,
            )
            result = MappingView.model_validate(mapping)
            session.commit()
            return result
    except MappingConflict:
        raise ApiError(
            409, "CONFLICT", "Source mapping has already been reviewed."
        ) from None
    except PermissionError:
        raise ApiError(403, "FORBIDDEN", "This operation is not permitted.") from None
    except (ConfigurationError, SQLAlchemyError):
        raise ApiError(
            503, "DEPENDENCY_UNAVAILABLE", "The service is not ready."
        ) from None
