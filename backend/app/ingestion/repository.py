"""Transaction-owned persistence operations for source metadata and versions."""

import hashlib
import json
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models.ingestion import DatasetSource, DatasetVersion
from app.ingestion.catalog import DatasetSelection
from app.ingestion.manifests import DatasetSourceManifest


class DatasetVersionConflict(ValueError):
    """A source version label is already associated with different metadata."""


def create_source(session: Session, selection: DatasetSelection) -> DatasetSource:
    """Stage a source record; registering it does not approve it for publication."""
    manifest = selection.manifest
    source = DatasetSource(
        name=manifest.source_name,
        publisher=manifest.publisher,
        source_url=str(manifest.source_url),
        domain=selection.domain,
        license_name=manifest.license_id,
        license_url=str(manifest.license_url),
        attribution=manifest.attribution_text,
        usage_restrictions=manifest.usage_restrictions,
        geography=manifest.geography,
        currency=manifest.currency,
        selection_review=selection.model_dump(mode="json", exclude={"manifest"}),
    )
    session.add(source)
    session.flush()
    return source


def register_version(
    session: Session, source_id: UUID, manifest: DatasetSourceManifest
) -> DatasetVersion:
    """Register an immutable version; the caller commits the transaction.

    Identical registrations return the same row. A changed manifest requires a
    new version label. The source row lock serializes concurrent registrations.
    """
    source = session.scalar(
        select(DatasetSource).where(DatasetSource.id == source_id).with_for_update()
    )
    if source is None:
        raise ValueError("Dataset source not found")
    source_metadata = (
        source.name, source.publisher, source.source_url, source.license_name,
        source.license_url, source.attribution, source.usage_restrictions,
        source.geography, source.currency,
    )
    manifest_metadata = (
        manifest.source_name, manifest.publisher, str(manifest.source_url),
        manifest.license_id, str(manifest.license_url), manifest.attribution_text,
        manifest.usage_restrictions, manifest.geography, manifest.currency,
    )
    if source_metadata != manifest_metadata:
        raise DatasetVersionConflict("Manifest source metadata does not match catalog")
    payload = manifest.model_dump(mode="json")
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    checksum = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    existing = session.scalar(
        select(DatasetVersion).where(
            DatasetVersion.source_id == source_id,
            DatasetVersion.version_label == manifest.source_version,
        )
    )
    if existing is not None:
        if existing.checksum != checksum or existing.file_manifest != payload:
            raise DatasetVersionConflict("Version label already has a different manifest")
        return existing
    coverage = manifest.date_coverage
    version = DatasetVersion(
        source_id=source_id,
        version_label=manifest.source_version,
        checksum=checksum,
        file_manifest=payload,
        coverage_start=coverage.start if coverage else None,
        coverage_end=coverage.end if coverage else None,
        schema_fingerprint=manifest.schema_fingerprint,
        retrieved_at=manifest.retrieved_at,
    )
    session.add(version)
    session.flush()
    return version
