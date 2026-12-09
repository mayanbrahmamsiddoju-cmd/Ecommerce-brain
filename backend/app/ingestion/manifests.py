from datetime import date
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl, model_validator

NonEmpty = Annotated[str, Field(min_length=1, max_length=1000)]
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class SourceFile(BaseModel):
    """A raw file's source-relative name and expected SHA-256 digest."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    path: NonEmpty
    sha256: Sha256


class DateCoverage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    start: date
    end: date

    @model_validator(mode="after")
    def check_order(self) -> "DateCoverage":
        if self.start > self.end:
            raise ValueError("Coverage start must not be after end")
        return self


class DatasetSourceManifest(BaseModel):
    """Descriptive metadata for one source version, not approval to ingest it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source_name: NonEmpty
    publisher: NonEmpty
    source_url: HttpUrl
    license_id: NonEmpty
    license_url: HttpUrl
    attribution_text: NonEmpty
    usage_restrictions: NonEmpty
    retrieved_at: AwareDatetime
    source_version: NonEmpty
    files: tuple[SourceFile, ...] = Field(min_length=1)
    geography: NonEmpty
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    date_coverage: DateCoverage | None = None
    schema_fingerprint: Sha256 | None = None

    @model_validator(mode="after")
    def check_duplicate_files(self) -> "DatasetSourceManifest":
        paths = [item.path.casefold() for item in self.files]
        if len(paths) != len(set(paths)):
            raise ValueError("Source file paths must be unique")
        return self
