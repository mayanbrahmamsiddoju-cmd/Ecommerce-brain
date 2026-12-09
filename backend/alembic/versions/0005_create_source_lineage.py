"""Create source entity mapping and provenance records.

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "source_entity_maps",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "dataset_source_id",
            sa.Uuid(),
            sa.ForeignKey("dataset_sources.id"),
            nullable=False,
        ),
        sa.Column("source_entity_type", sa.String(100), nullable=False),
        sa.Column("source_record_id", sa.Text(), nullable=False),
        sa.Column("canonical_entity_type", sa.String(100), nullable=False),
        sa.Column("canonical_entity_id", sa.Uuid(), nullable=False),
        sa.Column("mapping_method", sa.String(100), nullable=False),
        sa.Column("review_status", sa.String(20), nullable=False),
        sa.Column("review_evidence", sa.Text()),
        sa.Column("reviewed_by", sa.Uuid(), sa.ForeignKey("users.id")),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint(
            "dataset_source_id",
            "source_entity_type",
            "source_record_id",
            name="uq_source_entity_identity",
        ),
        sa.CheckConstraint(
            "review_status IN ('PENDING_REVIEW', 'APPROVED', 'REJECTED')",
            name="ck_source_entity_map_review_status",
        ),
        sa.CheckConstraint(
            "(review_status = 'PENDING_REVIEW' AND review_evidence IS NULL AND reviewed_by IS NULL AND reviewed_at IS NULL) OR "
            "(review_status IN ('APPROVED', 'REJECTED') AND review_evidence IS NOT NULL AND length(trim(review_evidence)) > 0 AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL)",
            name="ck_source_entity_map_review_evidence",
        ),
    )
    op.create_index(
        "ix_source_entity_map_target",
        "source_entity_maps",
        ["canonical_entity_type", "canonical_entity_id"],
    )
    op.create_table(
        "provenance_records",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("record_origin", sa.String(20), nullable=False),
        sa.Column(
            "dataset_version_id", sa.Uuid(), sa.ForeignKey("dataset_versions.id")
        ),
        sa.Column(
            "ingestion_batch_id", sa.Uuid(), sa.ForeignKey("ingestion_batches.id")
        ),
        sa.Column("source_record_id", sa.Text()),
        sa.Column("mapping_version", sa.String(100), nullable=False),
        sa.Column("transform_version", sa.String(100), nullable=False),
        sa.Column("scenario_id", sa.Uuid()),
        sa.Column("simulation_run_id", sa.Uuid()),
        sa.Column("generator_version", sa.String(100)),
        sa.Column("seed", sa.Integer()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "record_origin IN ('HISTORICAL', 'SIMULATED')", name="ck_provenance_origin"
        ),
        sa.CheckConstraint(
            "(record_origin = 'HISTORICAL' AND dataset_version_id IS NOT NULL "
            "AND ingestion_batch_id IS NOT NULL AND source_record_id IS NOT NULL "
            "AND simulation_run_id IS NULL) OR "
            "(record_origin = 'SIMULATED' AND simulation_run_id IS NOT NULL "
            "AND scenario_id IS NOT NULL AND generator_version IS NOT NULL AND seed IS NOT NULL)",
            name="ck_provenance_required_lineage",
        ),
    )
    op.create_index("ix_provenance_batch", "provenance_records", ["ingestion_batch_id"])


def downgrade() -> None:
    op.drop_table("provenance_records")
    op.drop_table("source_entity_maps")
