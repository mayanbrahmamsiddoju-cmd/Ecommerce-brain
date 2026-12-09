"""Create dataset catalog, version, batch, and quality-issue tables."""

import sqlalchemy as sa

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "dataset_sources",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("publisher", sa.String(255), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("domain", sa.String(100), nullable=False),
        sa.Column("license_name", sa.String(255), nullable=False),
        sa.Column("license_url", sa.Text(), nullable=False),
        sa.Column("attribution", sa.Text(), nullable=False),
        sa.Column("usage_restrictions", sa.Text(), nullable=False),
        sa.Column("geography", sa.String(255), nullable=False),
        sa.Column("currency", sa.String(3)),
        sa.Column("selection_review", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "dataset_versions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("source_id", sa.Uuid(), sa.ForeignKey("dataset_sources.id"), nullable=False),
        sa.Column("version_label", sa.String(255), nullable=False),
        sa.Column("checksum", sa.String(64), nullable=False),
        sa.Column("file_manifest", sa.JSON(), nullable=False),
        sa.Column("coverage_start", sa.Date()),
        sa.Column("coverage_end", sa.Date()),
        sa.Column("schema_fingerprint", sa.String(64)),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("source_id", "version_label", name="uq_dataset_source_version"),
        sa.CheckConstraint("coverage_start IS NULL OR coverage_end IS NULL OR coverage_start <= coverage_end", name="ck_dataset_coverage_order"),
    )
    op.execute("""CREATE FUNCTION reject_dataset_version_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'dataset versions are immutable'; END; $$""")
    op.execute("CREATE TRIGGER dataset_version_immutable BEFORE UPDATE OR DELETE ON dataset_versions FOR EACH ROW EXECUTE FUNCTION reject_dataset_version_mutation()")
    op.create_table(
        "ingestion_batches",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("dataset_version_id", sa.Uuid(), sa.ForeignKey("dataset_versions.id"), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("rows_read", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rows_accepted", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rows_rejected", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("mapping_version", sa.String(100), nullable=False),
        sa.Column("transform_version", sa.String(100), nullable=False),
        sa.Column("validation_summary", sa.JSON(), nullable=False),
        sa.Column("error_report_location", sa.Text()),
        sa.CheckConstraint("status IN ('PENDING', 'RUNNING', 'VALIDATED', 'PUBLISHED', 'QUARANTINED', 'FAILED')", name="ck_ingestion_batch_status"),
        sa.CheckConstraint("rows_read >= 0 AND rows_accepted >= 0 AND rows_rejected >= 0 AND rows_accepted + rows_rejected <= rows_read", name="ck_ingestion_batch_counts"),
        sa.CheckConstraint("completed_at IS NULL OR completed_at >= started_at", name="ck_ingestion_batch_times"),
    )
    op.create_index("ix_ingestion_batches_dataset_version_id", "ingestion_batches", ["dataset_version_id"])
    op.create_index("ix_ingestion_batches_status_started", "ingestion_batches", ["status", "started_at"])
    op.create_table(
        "data_quality_issues",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("batch_id", sa.Uuid(), sa.ForeignKey("ingestion_batches.id"), nullable=False),
        sa.Column("severity", sa.String(40), nullable=False),
        sa.Column("rule_code", sa.String(100), nullable=False),
        sa.Column("source_row", sa.Integer()),
        sa.Column("source_key", sa.Text()),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("resolution_status", sa.String(40), nullable=False),
    )
    op.create_index("ix_data_quality_issues_batch_id", "data_quality_issues", ["batch_id"])


def downgrade() -> None:
    op.drop_table("data_quality_issues")
    op.drop_table("ingestion_batches")
    op.drop_table("dataset_versions")
    op.execute("DROP FUNCTION reject_dataset_version_mutation()")
    op.drop_table("dataset_sources")
