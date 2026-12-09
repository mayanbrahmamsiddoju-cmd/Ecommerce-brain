"""Source discovery and review contracts; these do not publish datasets."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.ingestion.manifests import DatasetSourceManifest


class SelectionStatus(StrEnum):
    PENDING_REVIEW = "PENDING_REVIEW"
    SELECTED = "SELECTED"
    DECLINED = "DECLINED"


class DatasetSelection(BaseModel):
    """A documented selection decision, separate from source integrity checks."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    manifest: DatasetSourceManifest
    domain: str = Field(min_length=1, max_length=100)
    status: SelectionStatus = SelectionStatus.PENDING_REVIEW
    license_reviewed: bool = False
    privacy_reviewed: bool = False
    rationale: str | None = Field(default=None, max_length=4000)
    known_limitations: tuple[str, ...] = ()
    mapping_status: str = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def validate_decision(self) -> "DatasetSelection":
        if self.status != SelectionStatus.PENDING_REVIEW and (
            self.rationale is None or not self.rationale.strip()
        ):
            raise ValueError("A selection decision requires a rationale")
        if self.status == SelectionStatus.SELECTED and not (
            self.license_reviewed and self.privacy_reviewed
        ):
            raise ValueError("Selection requires license and privacy review")
        return self
