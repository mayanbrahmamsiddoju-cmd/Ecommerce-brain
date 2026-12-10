"""Canonical business entities with source lineage and explicit currencies.

Source-local timestamp text is retained separately from UTC instants. A source
without a documented timezone must not be silently treated as UTC.
"""

from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint(
            "name IS NULL OR length(trim(name)) > 0", name="ck_product_name_not_blank"
        ),
        Index("ix_product_name", "name"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    provenance_id: Mapped[UUID] = mapped_column(
        ForeignKey("provenance_records.id"), nullable=False
    )
    name: Mapped[str | None] = mapped_column(String(500))
    category: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Customer(Base):
    __tablename__ = "customers"
    __table_args__ = (
        UniqueConstraint("email", name="uq_customer_email"),
        CheckConstraint(
            "email IS NULL OR length(trim(email)) > 0",
            name="ck_customer_email_not_blank",
        ),
        Index("ix_customer_email", "email"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    provenance_id: Mapped[UUID] = mapped_column(
        ForeignKey("provenance_records.id"), nullable=False
    )
    email: Mapped[str | None] = mapped_column(String(255))
    city: Mapped[str | None] = mapped_column(String(100))
    state: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint("length(trim(status)) > 0", name="ck_order_status"),
        CheckConstraint(
            "total_amount IS NULL OR total_amount >= 0",
            name="ck_order_total_non_negative",
        ),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_order_currency"),
        Index("ix_order_customer", "customer_id"),
        Index("ix_order_placed_at", "placed_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    provenance_id: Mapped[UUID] = mapped_column(
        ForeignKey("provenance_records.id"), nullable=False
    )
    customer_id: Mapped[UUID | None] = mapped_column(ForeignKey("customers.id"))
    placed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_placed_at: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(40), nullable=False)
    total_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class OrderItem(Base):
    __tablename__ = "order_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_order_item_quantity_positive"),
        CheckConstraint("price >= 0", name="ck_order_item_price_non_negative"),
        CheckConstraint(
            "freight IS NULL OR freight >= 0", name="ck_order_item_freight_non_negative"
        ),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_order_item_currency"),
        Index("ix_order_item_order", "order_id"),
        Index("ix_order_item_product", "product_id"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    provenance_id: Mapped[UUID] = mapped_column(
        ForeignKey("provenance_records.id"), nullable=False
    )
    order_id: Mapped[UUID] = mapped_column(ForeignKey("orders.id"), nullable=False)
    product_id: Mapped[UUID] = mapped_column(ForeignKey("products.id"), nullable=False)
    quantity: Mapped[int] = mapped_column(nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    freight: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    currency: Mapped[str] = mapped_column(String(3), nullable=False)


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint("amount >= 0", name="ck_payment_amount_non_negative"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_payment_currency"),
        Index("ix_payment_order", "order_id"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    provenance_id: Mapped[UUID] = mapped_column(
        ForeignKey("provenance_records.id"), nullable=False
    )
    order_id: Mapped[UUID] = mapped_column(ForeignKey("orders.id"), nullable=False)
    payment_type: Mapped[str | None] = mapped_column(String(100))
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)


class StockLevel(Base):
    __tablename__ = "stock_levels"
    __table_args__ = (
        UniqueConstraint(
            "product_id", "recorded_at", name="uq_stock_level_product_time"
        ),
        CheckConstraint(
            "available_quantity >= 0", name="ck_stock_available_non_negative"
        ),
        CheckConstraint("reorder_level >= 0", name="ck_stock_reorder_non_negative"),
        Index("ix_stock_product", "product_id"),
        Index("ix_stock_recorded_at", "recorded_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    provenance_id: Mapped[UUID] = mapped_column(
        ForeignKey("provenance_records.id"), nullable=False
    )
    product_id: Mapped[UUID] = mapped_column(ForeignKey("products.id"), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    available_quantity: Mapped[int] = mapped_column(nullable=False)
    reorder_level: Mapped[int] = mapped_column(nullable=False)


class Campaign(Base):
    __tablename__ = "campaigns"
    __table_args__ = (
        CheckConstraint(
            "status IN ('scheduled', 'running', 'paused', 'completed')",
            name="ck_campaign_status",
        ),
        CheckConstraint("length(trim(name)) > 0", name="ck_campaign_name_not_blank"),
        Index("ix_campaign_started_at", "started_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    provenance_id: Mapped[UUID] = mapped_column(
        ForeignKey("provenance_records.id"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    channel: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class SupportTicket(Base):
    __tablename__ = "support_tickets"
    __table_args__ = (
        CheckConstraint(
            "status IN ('open', 'in_progress', 'resolved', 'closed')",
            name="ck_ticket_status",
        ),
        CheckConstraint(
            "priority IN ('low', 'medium', 'high', 'urgent')", name="ck_ticket_priority"
        ),
        Index("ix_ticket_customer", "customer_id"),
        Index("ix_ticket_created_at", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    provenance_id: Mapped[UUID] = mapped_column(
        ForeignKey("provenance_records.id"), nullable=False
    )
    customer_id: Mapped[UUID | None] = mapped_column(ForeignKey("customers.id"))
    subject: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    priority: Mapped[str] = mapped_column(String(20), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
