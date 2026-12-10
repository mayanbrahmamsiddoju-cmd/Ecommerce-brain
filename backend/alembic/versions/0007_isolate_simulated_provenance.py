"""Prevent simulated lineage from claiming a historical dataset or batch.

Revision ID: 0007
Revises: 0006
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(
        "ck_provenance_required_lineage", "provenance_records", type_="check"
    )
    op.create_check_constraint(
        "ck_provenance_required_lineage",
        "provenance_records",
        "(record_origin = 'HISTORICAL' AND dataset_version_id IS NOT NULL "
        "AND ingestion_batch_id IS NOT NULL AND source_record_id IS NOT NULL "
        "AND simulation_run_id IS NULL) OR "
        "(record_origin = 'SIMULATED' AND simulation_run_id IS NOT NULL "
        "AND scenario_id IS NOT NULL AND generator_version IS NOT NULL AND seed IS NOT NULL "
        "AND dataset_version_id IS NULL AND ingestion_batch_id IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_provenance_required_lineage", "provenance_records", type_="check"
    )
    op.create_check_constraint(
        "ck_provenance_required_lineage",
        "provenance_records",
        "(record_origin = 'HISTORICAL' AND dataset_version_id IS NOT NULL "
        "AND ingestion_batch_id IS NOT NULL AND source_record_id IS NOT NULL "
        "AND simulation_run_id IS NULL) OR "
        "(record_origin = 'SIMULATED' AND simulation_run_id IS NOT NULL "
        "AND scenario_id IS NOT NULL AND generator_version IS NOT NULL AND seed IS NOT NULL)",
    )
