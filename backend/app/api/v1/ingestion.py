"""Administrative dataset source registry; registration does not ingest files."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import ConfigurationError
from app.core.exceptions import ApiError
from app.core.permissions import Permission, Role
from app.database.models.audit_event import AuditEvent
from app.database.models.ingestion import DatasetSource
from app.database.models.user import User
from app.database.session import get_session
from app.dependencies import AuthenticatedUser, require_permission
from app.ingestion.catalog import DatasetSelection
from app.ingestion.repository import DatasetVersionConflict, create_source, register_version

router = APIRouter(prefix="/api/v1/ingestion", tags=["ingestion"])
Admin = Annotated[AuthenticatedUser, Depends(require_permission(Permission.MANAGE_INGESTION))]


class RegisterSourceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: UUID | None = None
    selection: DatasetSelection


class RegisteredSource(BaseModel):
    source_id: UUID
    dataset_version_id: UUID
    status: str


class SourceView(BaseModel):
    id: UUID
    name: str
    publisher: str
    source_url: str
    domain: str
    license_name: str
    license_url: str
    attribution: str
    usage_restrictions: str
    geography: str
    currency: str | None
    selection_review: dict

    model_config = ConfigDict(from_attributes=True)


def _check_admin(session: Session, admin: AuthenticatedUser) -> None:
    user = session.scalar(select(User).where(User.id == admin.id).with_for_update())
    if user is None or not user.is_active or user.role != Role.ADMIN:
        raise ApiError(403, "FORBIDDEN", "This operation is not permitted.")


@router.post("/sources", response_model=RegisteredSource, status_code=201)
def register_source(body: RegisterSourceRequest, request: Request, admin: Admin) -> RegisteredSource:
    """Register catalog metadata only; no source bytes are read or published."""
    manifest = body.selection.manifest
    # Database column lengths are narrower than the reusable manifest contract.
    if any(len(value) > 255 for value in (
        manifest.source_name, manifest.publisher, manifest.license_id,
        manifest.geography, manifest.source_version,
    )):
        raise ApiError(422, "VALIDATION_ERROR", "Source metadata exceeds the allowed length.")
    try:
        with get_session() as session:
            _check_admin(session, admin)
            if body.source_id is None:
                source = create_source(session, body.selection)
            else:
                source = session.get(DatasetSource, body.source_id)
                if source is None:
                    raise ApiError(404, "RESOURCE_NOT_FOUND", "Dataset source not found.")
                # Registering a version cannot change an existing review decision.
                review = body.selection.model_dump(mode="json", exclude={"manifest"})
                if source.selection_review != review or source.domain != body.selection.domain:
                    raise ApiError(409, "CONFLICT", "Source review does not match the catalog.")
            version = register_version(session, source.id, manifest)
            session.add(AuditEvent(
                actor_id=admin.id,
                action="DATASET_VERSION_REGISTERED",
                resource_type="DATASET_SOURCE",
                resource_id=source.id,
                request_id=request.state.request_id,
                after_data={"dataset_version_id": str(version.id)},
            ))
            result = RegisteredSource(source_id=source.id, dataset_version_id=version.id,
                                      status=body.selection.status.value)
            session.commit()
            return result
    except DatasetVersionConflict:
        raise ApiError(409, "CONFLICT", "Dataset version conflicts with existing metadata.") from None
    except (ConfigurationError, SQLAlchemyError):
        raise ApiError(503, "DEPENDENCY_UNAVAILABLE", "The service is not ready.") from None


@router.get("/sources")
def list_sources(
    admin: Admin,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict:
    try:
        with get_session() as session:
            _check_admin(session, admin)
            sources = session.scalars(
                select(DatasetSource).order_by(DatasetSource.created_at, DatasetSource.id)
                .offset(offset).limit(limit + 1)
            ).all()
            return {
                "items": [SourceView.model_validate(source) for source in sources[:limit]],
                "next_offset": offset + limit if len(sources) > limit else None,
            }
    except (ConfigurationError, SQLAlchemyError):
        raise ApiError(503, "DEPENDENCY_UNAVAILABLE", "The service is not ready.") from None
