"""Source identity mappings and record lineage for governed ingestion."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base


class SourceEntityMap(Base):
    __tablename__ = "source_entity_maps"
    __table_args__ = (
        UniqueConstraint(
            "dataset_source_id",
            "source_entity_type",
            "source_record_id",
            name="uq_source_entity_identity",
        ),
        CheckConstraint(
            "review_status IN ('PENDING_REVIEW', 'APPROVED', 'REJECTED')",
            name="ck_source_entity_map_review_status",
        ),
        CheckConstraint(
            "(review_status = 'PENDING_REVIEW' AND review_evidence IS NULL AND reviewed_by IS NULL AND reviewed_at IS NULL) OR "
            "(review_status IN ('APPROVED', 'REJECTED') AND review_evidence IS NOT NULL AND length(trim(review_evidence)) > 0 AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL)",
            name="ck_source_entity_map_review_evidence",
        ),
        Index(
            "ix_source_entity_map_target",
            "canonical_entity_type",
            "canonical_entity_id",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    dataset_source_id: Mapped[UUID] = mapped_column(
        ForeignKey("dataset_sources.id"), nullable=False
    )
    source_entity_type: Mapped[str] = mapped_column(String(100), nullable=False)
    source_record_id: Mapped[str] = mapped_column(Text, nullable=False)
    canonical_entity_type: Mapped[str] = mapped_column(String(100), nullable=False)
    canonical_entity_id: Mapped[UUID] = mapped_column(nullable=False)
    mapping_method: Mapped[str] = mapped_column(String(100), nullable=False)
    review_status: Mapped[str] = mapped_column(String(20), nullable=False)
    review_evidence: Mapped[str | None] = mapped_column(Text)
    reviewed_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProvenanceRecord(Base):
    __tablename__ = "provenance_records"
    __table_args__ = (
        CheckConstraint(
            "record_origin IN ('HISTORICAL', 'SIMULATED')", name="ck_provenance_origin"
        ),
        CheckConstraint(
            "(record_origin = 'HISTORICAL' AND dataset_version_id IS NOT NULL "
            "AND ingestion_batch_id IS NOT NULL AND source_record_id IS NOT NULL "
            "AND simulation_run_id IS NULL) OR "
            "(record_origin = 'SIMULATED' AND simulation_run_id IS NOT NULL "
            "AND scenario_id IS NOT NULL AND generator_version IS NOT NULL AND seed IS NOT NULL "
            "AND dataset_version_id IS NULL AND ingestion_batch_id IS NULL)",
            name="ck_provenance_required_lineage",
        ),
        Index("ix_provenance_batch", "ingestion_batch_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    record_origin: Mapped[str] = mapped_column(String(20), nullable=False)
    dataset_version_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("dataset_versions.id")
    )
    ingestion_batch_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("ingestion_batches.id")
    )
    source_record_id: Mapped[str | None] = mapped_column(Text)
    mapping_version: Mapped[str] = mapped_column(String(100), nullable=False)
    transform_version: Mapped[str] = mapped_column(String(100), nullable=False)
    scenario_id: Mapped[UUID | None] = mapped_column()
    simulation_run_id: Mapped[UUID | None] = mapped_column()
    generator_version: Mapped[str | None] = mapped_column(String(100))
    seed: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
