"""Add provenance and source currency to canonical business entities.

Revision ID: 0008
Revises: 0007

Legacy rows lack the lineage required to safely classify them. Upgrade fails
rather than deleting rows or inventing provenance. Back up and reconcile any
such records before rerunning this migration.
"""

import sqlalchemy as sa

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

_TABLES = (
    "products",
    "customers",
    "orders",
    "order_items",
    "stock_levels",
    "campaigns",
    "support_tickets",
)


def upgrade() -> None:
    connection = op.get_bind()
    for table in _TABLES:
        if connection.execute(
            sa.text(f"SELECT EXISTS (SELECT 1 FROM {table})")
        ).scalar_one():
            raise RuntimeError(
                f"Cannot migrate {table}: existing records need reviewed provenance"
            )
    for table in _TABLES:
        op.add_column(table, sa.Column("provenance_id", sa.Uuid(), nullable=False))
        op.create_foreign_key(
            f"fk_{table}_provenance",
            table,
            "provenance_records",
            ["provenance_id"],
            ["id"],
        )
    op.drop_constraint("ck_product_category", "products", type_="check")
    op.alter_column("products", "name", existing_type=sa.String(500), nullable=True)
    op.alter_column(
        "products",
        "category",
        existing_type=sa.String(50),
        type_=sa.String(100),
        nullable=True,
    )
    op.alter_column("customers", "email", existing_type=sa.String(255), nullable=True)
    op.alter_column("orders", "customer_id", existing_type=sa.Uuid(), nullable=True)
    op.alter_column(
        "orders", "placed_at", existing_type=sa.DateTime(timezone=True), nullable=True
    )
    op.add_column("orders", sa.Column("source_placed_at", sa.String(100)))
    op.alter_column(
        "orders", "status", existing_type=sa.String(20), type_=sa.String(40)
    )
    op.drop_constraint("ck_order_status", "orders", type_="check")
    op.create_check_constraint("ck_order_status", "orders", "length(trim(status)) > 0")
    op.alter_column(
        "orders",
        "total_amount_inr",
        new_column_name="total_amount",
        existing_type=sa.Numeric(12, 2),
        type_=sa.Numeric(18, 2),
        nullable=True,
    )
    op.add_column("orders", sa.Column("currency", sa.String(3), nullable=False))
    op.create_check_constraint("ck_order_currency", "orders", "currency ~ '^[A-Z]{3}$'")
    op.alter_column(
        "order_items",
        "price_inr",
        new_column_name="price",
        existing_type=sa.Numeric(12, 2),
        type_=sa.Numeric(18, 2),
    )
    op.add_column("order_items", sa.Column("freight", sa.Numeric(18, 2)))
    op.add_column("order_items", sa.Column("currency", sa.String(3), nullable=False))
    op.create_check_constraint(
        "ck_order_item_freight_non_negative",
        "order_items",
        "freight IS NULL OR freight >= 0",
    )
    op.create_check_constraint(
        "ck_order_item_currency", "order_items", "currency ~ '^[A-Z]{3}$'"
    )
    op.alter_column("campaigns", "channel", existing_type=sa.String(100), nullable=True)
    op.alter_column(
        "support_tickets", "customer_id", existing_type=sa.Uuid(), nullable=True
    )
    op.create_table(
        "payments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "provenance_id",
            sa.Uuid(),
            sa.ForeignKey("provenance_records.id"),
            nullable=False,
        ),
        sa.Column("order_id", sa.Uuid(), sa.ForeignKey("orders.id"), nullable=False),
        sa.Column("payment_type", sa.String(100)),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.CheckConstraint("amount >= 0", name="ck_payment_amount_non_negative"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_payment_currency"),
    )
    op.create_index("ix_payment_order", "payments", ["order_id"])


def downgrade() -> None:
    raise RuntimeError("Downgrade requires a reviewed data migration and backup")
