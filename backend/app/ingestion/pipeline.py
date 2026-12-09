"""Contracts shared by ingestion pipeline stages."""

from enum import StrEnum
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator


class BatchStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    VALIDATED = "VALIDATED"
    PUBLISHED = "PUBLISHED"
    QUARANTINED = "QUARANTINED"
    FAILED = "FAILED"


class IngestionBatchResult(BaseModel):
    """Summary of a batch; persistence and publication are separate operations."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    batch_id: UUID
    source_version_id: UUID
    status: BatchStatus
    rows_read: int = Field(ge=0)
    rows_accepted: int = Field(ge=0)
    rows_rejected: int = Field(ge=0)
    validation_counts: dict[str, int]
    mapping_version: str = Field(min_length=1, max_length=100)
    transform_version: str = Field(min_length=1, max_length=100)
    started_at: AwareDatetime
    completed_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def validate_summary(self) -> "IngestionBatchResult":
        if self.rows_accepted + self.rows_rejected > self.rows_read:
            raise ValueError("Accepted and rejected rows cannot exceed rows read")
        if any(count < 0 for count in self.validation_counts.values()):
            raise ValueError("Validation counts cannot be negative")
        if self.completed_at is not None and self.completed_at < self.started_at:
            raise ValueError("Completion cannot precede the start")
        return self
