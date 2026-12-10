"""Source discovery and review contracts; these do not publish datasets."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.ingestion.manifests import DatasetSourceManifest


class SelectionStatus(StrEnum):
    PENDING_REVIEW = "PENDING_REVIEW"
    SELECTED = "SELECTED"
    DECLINED = "DECLINED"


class RetrievalTimeBasis(StrEnum):
    UNKNOWN = "UNKNOWN"
    OPERATOR_REPORTED = "OPERATOR_REPORTED"
    FILE_MODIFICATION_TIME = "FILE_MODIFICATION_TIME"


def review_for_version(review: dict, version_id: str) -> dict | None:
    """Return only the decision bound to the requested immutable version."""
    versions = review.get("versions")
    if isinstance(versions, dict) and isinstance(versions.get(version_id), dict):
        return versions[version_id]
    if review.get("dataset_version_id") == version_id:
        return {
            k: v
            for k, v in review.items()
            if k not in ("dataset_version_id", "versions")
        }
    return None


def update_version_review(current: dict, version_id: str, decision: dict) -> dict:
    """Retain decisions for other versions and migrate a bound legacy decision."""
    versions = dict(current.get("versions", {}))
    previous_id = current.get("dataset_version_id")
    if isinstance(previous_id, str) and previous_id not in versions:
        previous = review_for_version(current, previous_id)
        if previous is not None:
            versions[previous_id] = previous
    versions[version_id] = decision
    return {**decision, "dataset_version_id": version_id, "versions": versions}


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
    retrieval_time_basis: RetrievalTimeBasis = RetrievalTimeBasis.UNKNOWN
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
