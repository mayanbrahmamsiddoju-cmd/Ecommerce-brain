"""Administrative dataset source registry; registration does not ingest files."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import ConfigurationError
from app.core.exceptions import ApiError
from app.core.permissions import Permission, Role
from app.database.models.audit_event import AuditEvent
from app.database.models.ingestion import (
    DataQualityIssue,
    DatasetSource,
    DatasetVersion,
    IngestionBatch,
)
from app.database.models.user import User
from app.database.session import get_session
from app.dependencies import AuthenticatedUser, require_permission
from app.ingestion.catalog import DatasetSelection, update_version_review
from app.ingestion.mapping_batch import (
    MappingBatchError,
    create_pending_source_mappings,
)
from app.ingestion.mapping_review_batch import review_source_key_batch
from app.ingestion.olist_quarantine_plan import QuarantinePlanError
from app.ingestion.olist_quarantine_service import (
    QuarantineConflict,
    record_olist_quarantine,
)
from app.ingestion.paths import ingestion_directories
from app.ingestion.publication import PublicationError, publish_batch, validate_batch
from app.ingestion.repository import (
    DatasetVersionConflict,
    create_source,
    register_version,
)
from app.ingestion.staging_service import StagingBatchConflict, stage_registered_csv

router = APIRouter(prefix="/api/v1/ingestion", tags=["ingestion"])
Admin = Annotated[
    AuthenticatedUser, Depends(require_permission(Permission.MANAGE_INGESTION))
]


class RegisterSourceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: UUID | None = None
    selection: DatasetSelection


class StageBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    batch_id: UUID
    dataset_version_id: UUID
    file_name: str = Field(min_length=1, max_length=1000)
    required_columns: tuple[str, ...] = Field(max_length=200)
    key_columns: tuple[str, ...] = Field(min_length=1, max_length=200)
    nonnegative_decimal_columns: tuple[str, ...] = Field(default=(), max_length=200)
    timestamp_columns: tuple[str, ...] = Field(default=(), max_length=200)
    mapping_version: str = Field(min_length=1, max_length=100)
    transform_version: str = Field(min_length=1, max_length=100)


class BatchMappingReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    staged_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    evidence: str = Field(min_length=1, max_length=4000)


class StageBatchResponse(BaseModel):
    batch_id: UUID
    status: str
    staging_completed: bool
    rows_read: int
    rows_accepted: int
    rows_rejected: int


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
def register_source(
    body: RegisterSourceRequest, request: Request, admin: Admin
) -> RegisteredSource:
    """Register catalog metadata only; no source bytes are read or published."""
    manifest = body.selection.manifest
    # Database column lengths are narrower than the reusable manifest contract.
    if any(
        len(value) > 255
        for value in (
            manifest.source_name,
            manifest.publisher,
            manifest.license_id,
            manifest.geography,
            manifest.source_version,
        )
    ):
        raise ApiError(
            422, "VALIDATION_ERROR", "Source metadata exceeds the allowed length."
        )
    try:
        with get_session() as session:
            _check_admin(session, admin)
            if body.source_id is None:
                source = create_source(session, body.selection)
            else:
                source = session.scalar(
                    select(DatasetSource)
                    .where(DatasetSource.id == body.source_id)
                    .with_for_update()
                )
                if source is None:
                    raise ApiError(
                        404, "RESOURCE_NOT_FOUND", "Dataset source not found."
                    )
                if source.domain != body.selection.domain:
                    raise ApiError(
                        409, "CONFLICT", "Source domain does not match the catalog."
                    )
            version = register_version(session, source.id, manifest)
            # A selection applies only to the exact immutable version reviewed.
            review = update_version_review(
                source.selection_review,
                str(version.id),
                body.selection.model_dump(mode="json", exclude={"manifest"}),
            )
            if source.selection_review != review:
                session.add(
                    AuditEvent(
                        actor_id=admin.id,
                        action="DATASET_REVIEW_UPDATED",
                        resource_type="DATASET_SOURCE",
                        resource_id=source.id,
                        request_id=request.state.request_id,
                        before_data=source.selection_review,
                        after_data=review,
                    )
                )
                source.selection_review = review
            session.add(
                AuditEvent(
                    actor_id=admin.id,
                    action="DATASET_VERSION_REGISTERED",
                    resource_type="DATASET_SOURCE",
                    resource_id=source.id,
                    request_id=request.state.request_id,
                    after_data={"dataset_version_id": str(version.id)},
                )
            )
            result = RegisteredSource(
                source_id=source.id,
                dataset_version_id=version.id,
                status=body.selection.status.value,
            )
            session.commit()
            return result
    except DatasetVersionConflict:
        raise ApiError(
            409, "CONFLICT", "Dataset version conflicts with existing metadata."
        ) from None
    except (ConfigurationError, SQLAlchemyError):
        raise ApiError(
            503, "DEPENDENCY_UNAVAILABLE", "The service is not ready."
        ) from None


@router.post("/batches", response_model=StageBatchResponse)
def start_batch(
    body: StageBatchRequest, request: Request, admin: Admin
) -> StageBatchResponse:
    """Stage a registered CSV; this does not publish canonical business data."""
    try:
        with get_session() as session:
            _check_admin(session, admin)
            version = session.get(DatasetVersion, body.dataset_version_id)
            if version is None:
                raise ApiError(404, "RESOURCE_NOT_FOUND", "Dataset version not found.")
            # Serialize the existence check with staging and its audit event.
            # The staging service takes the same source lock before creating a batch.
            source = session.scalar(
                select(DatasetSource)
                .where(DatasetSource.id == version.source_id)
                .with_for_update()
            )
            if source is None:
                raise ApiError(404, "RESOURCE_NOT_FOUND", "Dataset source not found.")
            raw_dir, staging_dir = ingestion_directories(
                source.name, version.version_label
            )
            existing = session.get(IngestionBatch, body.batch_id)
            batch = stage_registered_csv(
                session,
                batch_id=body.batch_id,
                dataset_version_id=body.dataset_version_id,
                raw_version_dir=raw_dir,
                staging_root=staging_dir,
                file_name=body.file_name,
                required_columns=body.required_columns,
                key_columns=body.key_columns,
                nonnegative_decimal_columns=body.nonnegative_decimal_columns,
                timestamp_columns=body.timestamp_columns,
                mapping_version=body.mapping_version,
                transform_version=body.transform_version,
            )
            if existing is None:
                session.add(
                    AuditEvent(
                        actor_id=admin.id,
                        action="INGESTION_BATCH_STAGED",
                        resource_type="INGESTION_BATCH",
                        resource_id=batch.id,
                        request_id=request.state.request_id,
                        after_data={"status": batch.status},
                    )
                )
            result = StageBatchResponse(
                batch_id=batch.id,
                status=batch.status,
                staging_completed=batch.validation_summary.get("staging_completed")
                is True,
                rows_read=batch.rows_read,
                rows_accepted=batch.rows_accepted,
                rows_rejected=batch.rows_rejected,
            )
            session.commit()
            return result
    except StagingBatchConflict:
        raise ApiError(
            409, "IDEMPOTENCY_CONFLICT", "Batch conflicts with an existing request."
        ) from None
    except ValueError:
        raise ApiError(422, "VALIDATION_ERROR", "The batch cannot be staged.") from None
    except (ConfigurationError, SQLAlchemyError, OSError):
        raise ApiError(
            503, "DEPENDENCY_UNAVAILABLE", "The service is not ready."
        ) from None


def _transition_batch(
    batch_id: UUID, request: Request, admin: AuthenticatedUser, *, publish: bool
) -> StageBatchResponse:
    """Apply a canonical transition and audit it in the same transaction."""
    try:
        with get_session() as session:
            _check_admin(session, admin)
            batch = session.get(IngestionBatch, batch_id)
            if batch is None:
                raise ApiError(404, "RESOURCE_NOT_FOUND", "Ingestion batch not found.")
            version = session.get(DatasetVersion, batch.dataset_version_id)
            source = (
                session.scalar(
                    select(DatasetSource)
                    .where(DatasetSource.id == version.source_id)
                    .with_for_update()
                )
                if version
                else None
            )
            if version is None or source is None:
                raise ApiError(409, "CONFLICT", "The batch source is unavailable.")
            batch = session.scalar(
                select(IngestionBatch)
                .where(IngestionBatch.id == batch_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if batch is None or batch.dataset_version_id != version.id:
                raise ApiError(409, "CONFLICT", "The batch source is unavailable.")
            _, staging_root = ingestion_directories(source.name, version.version_label)
            previous_status = batch.status
            if publish:
                publish_batch(session, batch, staging_root / str(batch_id))
            else:
                validate_batch(session, batch, staging_root / str(batch_id))
            if not publish or batch.status != previous_status:
                session.add(
                    AuditEvent(
                        actor_id=admin.id,
                        action="INGESTION_BATCH_PUBLISHED"
                        if publish
                        else "INGESTION_BATCH_VALIDATED",
                        resource_type="INGESTION_BATCH",
                        resource_id=batch.id,
                        request_id=request.state.request_id,
                        before_data={"status": previous_status},
                        after_data={"status": batch.status},
                    )
                )
            result = StageBatchResponse(
                batch_id=batch.id,
                status=batch.status,
                staging_completed=batch.validation_summary.get("staging_completed")
                is True,
                rows_read=batch.rows_read,
                rows_accepted=batch.rows_accepted,
                rows_rejected=batch.rows_rejected,
            )
            session.commit()
            return result
    except (PublicationError, StagingBatchConflict, ValueError):
        raise ApiError(
            409, "CONFLICT", "The batch cannot be transitioned safely."
        ) from None
    except (ConfigurationError, SQLAlchemyError, OSError):
        raise ApiError(
            503, "DEPENDENCY_UNAVAILABLE", "The service is not ready."
        ) from None


@router.post("/batches/{batch_id}/validate", response_model=StageBatchResponse)
def validate_canonical_batch(
    batch_id: UUID, request: Request, admin: Admin
) -> StageBatchResponse:
    return _transition_batch(batch_id, request, admin, publish=False)


@router.post("/batches/{batch_id}/publish", response_model=StageBatchResponse)
def publish_canonical_batch(
    batch_id: UUID, request: Request, admin: Admin
) -> StageBatchResponse:
    return _transition_batch(batch_id, request, admin, publish=True)


@router.post("/versions/{version_id}/time-quarantine")
def quarantine_olist_times(version_id: UUID, request: Request, admin: Admin) -> dict:
    """Record time-related data-quality issues without publishing the dataset."""
    try:
        with get_session() as session:
            _check_admin(session, admin)
            version = session.get(DatasetVersion, version_id)
            source = session.get(DatasetSource, version.source_id) if version else None
            if version is None or source is None:
                raise ApiError(404, "RESOURCE_NOT_FOUND", "Dataset version not found.")
            _, staging_root = ingestion_directories(source.name, version.version_label)
            result = record_olist_quarantine(session, version_id, staging_root)
            if result["created"]:
                session.add(
                    AuditEvent(
                        actor_id=admin.id,
                        action="INGESTION_TIME_QUARANTINE_RECORDED",
                        resource_type="DATASET_SOURCE",
                        resource_id=source.id,
                        request_id=request.state.request_id,
                        after_data={
                            "dataset_version_id": str(version_id),
                            "plan_sha256": result["plan_sha256"],
                            "excluded_counts": result["excluded_counts"],
                        },
                    )
                )
            session.commit()
            return result
    except (QuarantineConflict, QuarantinePlanError, StagingBatchConflict):
        raise ApiError(
            409, "CONFLICT", "The quarantine plan cannot be recorded safely."
        ) from None
    except (ConfigurationError, SQLAlchemyError, OSError):
        raise ApiError(
            503, "DEPENDENCY_UNAVAILABLE", "The service is not ready."
        ) from None


@router.post("/batches/{batch_id}/mapping-proposals")
def propose_batch_mappings(batch_id: UUID, request: Request, admin: Admin) -> dict:
    """Create pending identity mappings, never approvals or canonical records."""
    try:
        with get_session() as session:
            _check_admin(session, admin)
            batch = session.get(IngestionBatch, batch_id)
            version = (
                session.get(DatasetVersion, batch.dataset_version_id) if batch else None
            )
            if batch is None or version is None:
                raise ApiError(404, "RESOURCE_NOT_FOUND", "Ingestion batch not found.")
            source = session.get(DatasetSource, version.source_id)
            if source is None:
                raise ApiError(409, "CONFLICT", "The batch source is unavailable.")
            _, staging_root = ingestion_directories(source.name, version.version_label)
            examined, created = create_pending_source_mappings(
                session, batch_id, staging_root / str(batch_id)
            )
            if created:
                session.add(
                    AuditEvent(
                        actor_id=admin.id,
                        action="SOURCE_MAPPING_BATCH_PROPOSED",
                        resource_type="INGESTION_BATCH",
                        resource_id=batch_id,
                        request_id=request.state.request_id,
                        after_data={"examined": examined, "created": created},
                    )
                )
            session.commit()
            return {"batch_id": batch_id, "examined": examined, "created": created}
    except (MappingBatchError, StagingBatchConflict):
        raise ApiError(409, "CONFLICT", "The batch cannot be mapped safely.") from None
    except (ConfigurationError, SQLAlchemyError, OSError):
        raise ApiError(
            503, "DEPENDENCY_UNAVAILABLE", "The service is not ready."
        ) from None


@router.post("/batches/{batch_id}/mapping-review")
def review_batch_mappings(
    batch_id: UUID, body: BatchMappingReviewRequest, request: Request, admin: Admin
) -> dict:
    """Review deterministic identities, not cross-source links or publication."""
    try:
        with get_session() as session:
            _check_admin(session, admin)
            batch = session.get(IngestionBatch, batch_id)
            version = (
                session.get(DatasetVersion, batch.dataset_version_id) if batch else None
            )
            if batch is None or version is None:
                raise ApiError(404, "RESOURCE_NOT_FOUND", "Ingestion batch not found.")
            source = session.get(DatasetSource, version.source_id)
            if source is None:
                raise ApiError(409, "CONFLICT", "The batch source is unavailable.")
            _, staging_root = ingestion_directories(source.name, version.version_label)
            examined, approved = review_source_key_batch(
                session,
                batch_id,
                staging_root / str(batch_id),
                reviewer_id=admin.id,
                evidence=body.evidence,
                staged_sha256=body.staged_sha256,
                request_id=request.state.request_id,
            )
            session.commit()
            return {"batch_id": batch_id, "examined": examined, "approved": approved}
    except PermissionError:
        raise ApiError(403, "FORBIDDEN", "This operation is not permitted.") from None
    except (MappingBatchError, StagingBatchConflict, ValueError):
        raise ApiError(
            409, "CONFLICT", "The batch cannot be reviewed safely."
        ) from None
    except (ConfigurationError, SQLAlchemyError, OSError):
        raise ApiError(
            503, "DEPENDENCY_UNAVAILABLE", "The service is not ready."
        ) from None


@router.get("/batches/{batch_id}")
def get_batch(batch_id: UUID, admin: Admin) -> dict:
    try:
        with get_session() as session:
            _check_admin(session, admin)
            batch = session.get(IngestionBatch, batch_id)
            if batch is None:
                raise ApiError(404, "RESOURCE_NOT_FOUND", "Ingestion batch not found.")
            return {
                "id": batch.id,
                "dataset_version_id": batch.dataset_version_id,
                "status": batch.status,
                "started_at": batch.started_at,
                "completed_at": batch.completed_at,
                "rows_read": batch.rows_read,
                "rows_accepted": batch.rows_accepted,
                "rows_rejected": batch.rows_rejected,
                "mapping_version": batch.mapping_version,
                "transform_version": batch.transform_version,
                "validation_summary": batch.validation_summary,
            }
    except (ConfigurationError, SQLAlchemyError):
        raise ApiError(
            503, "DEPENDENCY_UNAVAILABLE", "The service is not ready."
        ) from None


@router.get("/batches/{batch_id}/issues")
def list_batch_issues(
    batch_id: UUID,
    admin: Admin,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict:
    try:
        with get_session() as session:
            _check_admin(session, admin)
            if session.get(IngestionBatch, batch_id) is None:
                raise ApiError(404, "RESOURCE_NOT_FOUND", "Ingestion batch not found.")
            issues = session.scalars(
                select(DataQualityIssue)
                .where(DataQualityIssue.batch_id == batch_id)
                .order_by(DataQualityIssue.id)
                .offset(offset)
                .limit(limit + 1)
            ).all()
            return {
                "items": [
                    {
                        "id": issue.id,
                        "severity": issue.severity,
                        "rule_code": issue.rule_code,
                        "source_row": issue.source_row,
                        "resolution_status": issue.resolution_status,
                    }
                    for issue in issues[:limit]
                ],
                "next_offset": offset + limit if len(issues) > limit else None,
            }
    except (ConfigurationError, SQLAlchemyError):
        raise ApiError(
            503, "DEPENDENCY_UNAVAILABLE", "The service is not ready."
        ) from None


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
                select(DatasetSource)
                .order_by(DatasetSource.created_at, DatasetSource.id)
                .offset(offset)
                .limit(limit + 1)
            ).all()
            return {
                "items": [
                    SourceView.model_validate(source) for source in sources[:limit]
                ],
                "next_offset": offset + limit if len(sources) > limit else None,
            }
    except (ConfigurationError, SQLAlchemyError):
        raise ApiError(
            503, "DEPENDENCY_UNAVAILABLE", "The service is not ready."
        ) from None
