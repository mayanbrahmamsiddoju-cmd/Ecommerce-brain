"""Publish approved staged records to canonical business tables.

This module is a placeholder; actual transformation and publication remain
implementation work for a later phase. The caller owns the transaction.
"""

from pathlib import Path

from sqlalchemy.orm import Session

from app.database.models.ingestion import IngestionBatch


class PublicationNotImplemented(NotImplementedError):
    """Canonical publication is not yet implemented for this source type."""


def publish_batch(
    session: Session, batch: IngestionBatch, staging_directory: Path
) -> None:
    """Placeholder for idempotent canonical publication from approved staging.

    Actual publication requires source-specific transformation logic, approved
    source-entity mappings, and transaction-safe creation of provenance records.
    This placeholder rejects all calls; remove it when implementing Phase 5.
    """
    raise PublicationNotImplemented(
        "Canonical publication is deferred to Phase 5; Phase 4 demonstrates "
        "staging, quarantine, batch tracking, and mapping review only."
    )
