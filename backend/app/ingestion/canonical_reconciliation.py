"""Compare reviewed Olist publication with its checksum-verified raw source."""

import csv
import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import ValidationError
from sqlalchemy import distinct, func, select
from sqlalchemy.orm import Session, aliased

from app.business.sales.repository import (
    SalesDataUnavailable,
    _require_published_olist_cohort,
)
from app.database.models.canonical import Order, OrderItem, Product
from app.database.models.ingestion import DatasetSource, DatasetVersion
from app.database.models.lineage import ProvenanceRecord
from app.ingestion.catalog import review_for_version
from app.ingestion.manifests import DatasetSourceManifest
from app.ingestion.olist_acquisition import FILES
from app.ingestion.olist_quarantine_plan import QuarantinePlanError
from app.ingestion.olist_quarantine_service import (
    QuarantineConflict,
    record_olist_quarantine,
)
from app.ingestion.olist_reconciliation import (
    ReconciliationError,
    StatusAggregate,
    reconcile_olist_statuses,
)
from app.ingestion.raw_verification import VerificationStatus, verify_raw_files


def _verify_item_relationships(
    session: Session, order_batch: UUID, item_batch: UUID
) -> None:
    """Verify each item's documented source order against its actual parent."""
    item_lineage = aliased(ProvenanceRecord)
    order_lineage = aliased(ProvenanceRecord)
    rows = session.execute(
        select(
            item_lineage.source_record_id,
            order_lineage.source_record_id,
            order_lineage.record_origin,
            order_lineage.ingestion_batch_id,
        )
        .select_from(OrderItem)
        .join(item_lineage, OrderItem.provenance_id == item_lineage.id)
        .join(Order, OrderItem.order_id == Order.id)
        .join(order_lineage, Order.provenance_id == order_lineage.id)
        .where(item_lineage.ingestion_batch_id == item_batch)
        .execution_options(yield_per=1000)
    )
    for source_key, order_key, origin, parent_batch in rows:
        try:
            parts = json.loads(source_key)
        except (TypeError, ValueError):
            raise ReconciliationError("Invalid canonical item source key") from None
        if (
            not isinstance(parts, list)
            or len(parts) != 2
            or not all(isinstance(part, str) and part.strip() for part in parts)
            or parts[0] != order_key
            or origin != "HISTORICAL"
            or parent_batch != order_batch
        ):
            raise ReconciliationError(
                "Canonical item relationship does not match source"
            )


def _verify_order_timestamp(
    original: str, instant: datetime | None, timezone: str | None
) -> None:
    """Check the instant against the source wall time independently of the loader."""
    try:
        if len(original) < 19 or original[10] not in ("T", " "):
            raise ValueError
        parsed = datetime.fromisoformat(original)
        if instant is None or instant.utcoffset() is None:
            raise ValueError
        if parsed.utcoffset() is not None:
            matches = parsed.astimezone(UTC) == instant.astimezone(UTC)
        else:
            if not timezone:
                raise ValueError
            zone = ZoneInfo(timezone)
            local = instant.astimezone(zone)
            matches = local.replace(tzinfo=None) == parsed
            # Both folds must have the same offset, excluding gaps and overlaps.
            matches = matches and (
                parsed.replace(tzinfo=zone, fold=0).utcoffset()
                == parsed.replace(tzinfo=zone, fold=1).utcoffset()
            )
        if not matches:
            raise ValueError
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        raise ReconciliationError(
            "Canonical order timestamp does not match the source"
        ) from None


def _verify_source_rows(
    session: Session,
    manifest: DatasetSourceManifest,
    raw_dir: Path,
    order_batch: UUID,
    item_batch: UUID,
    source_timezone: str | None,
    excluded_orders: frozenset[int] = frozenset(),
    excluded_items: frozenset[int] = frozenset(),
) -> None:
    """Compare source identities, timestamps and values without exposing keys."""
    with (raw_dir / FILES[0]).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        orders = {}
        for row in reader:
            if reader.line_num not in excluded_orders:
                orders[row["order_id"]] = (
                    row["order_status"],
                    row["order_purchase_timestamp"],
                )
    with (raw_dir / FILES[1]).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        items = {}
        for row in reader:
            if reader.line_num not in excluded_items:
                items[(row["order_id"], row["order_item_id"])] = (
                    row["price"],
                    row["freight_value"],
                    row["product_id"],
                )

    rows = session.execute(
        select(
            ProvenanceRecord.source_record_id,
            Order.status,
            Order.source_placed_at,
            Order.placed_at,
        )
        .select_from(Order)
        .join(ProvenanceRecord, Order.provenance_id == ProvenanceRecord.id)
        .where(ProvenanceRecord.ingestion_batch_id == order_batch)
        .execution_options(yield_per=1000)
    )
    for key, status, original_time, placed_at in rows:
        source = orders.pop(key, None)
        if source is None or source != (status, original_time):
            raise ReconciliationError("Canonical order values do not match the source")
        _verify_order_timestamp(source[1], placed_at, source_timezone)
    if orders:
        raise ReconciliationError("Canonical order identities do not match the source")

    product_lineage = aliased(ProvenanceRecord)
    rows = session.execute(
        select(
            ProvenanceRecord.source_record_id,
            OrderItem.price,
            OrderItem.freight,
            OrderItem.quantity,
            product_lineage.source_record_id,
            product_lineage.record_origin,
            product_lineage.dataset_version_id,
            ProvenanceRecord.dataset_version_id,
        )
        .select_from(OrderItem)
        .join(ProvenanceRecord, OrderItem.provenance_id == ProvenanceRecord.id)
        .join(Product, OrderItem.product_id == Product.id)
        .join(product_lineage, Product.provenance_id == product_lineage.id)
        .where(ProvenanceRecord.ingestion_batch_id == item_batch)
        .execution_options(yield_per=1000)
    )
    for (
        key,
        price,
        freight,
        quantity,
        product_key,
        origin,
        product_version,
        item_version,
    ) in rows:
        try:
            parts = json.loads(key)
            source = items.pop(tuple(parts), None) if isinstance(parts, list) else None
        except (TypeError, ValueError):
            raise ReconciliationError("Invalid canonical item identity") from None
        if (
            source is None
            or quantity != 1
            or price != Decimal(source[0])
            or freight != Decimal(source[1])
            or product_key != source[2]
            or origin != "HISTORICAL"
            or product_version != item_version
        ):
            raise ReconciliationError("Canonical item values do not match the source")
    if items:
        raise ReconciliationError("Canonical item identities do not match the source")
    if any(
        result.status != VerificationStatus.VERIFIED
        for result in verify_raw_files(manifest, raw_dir)
    ):
        raise ReconciliationError("Source file verification failed")


def reconcile_published_olist(
    session: Session,
    *,
    dataset_version_id: UUID,
    raw_version_dir: Path,
    staging_root: Path | None = None,
) -> tuple[StatusAggregate, ...]:
    """Return matching source aggregates, or fail without modifying business data.

    The comparison covers the complete published orders and items files by
    source status; it does not establish UTC coverage or approve a KPI policy.
    """
    version = session.get(DatasetVersion, dataset_version_id)
    if version is None:
        raise ReconciliationError("Dataset version not found")
    try:
        manifest = DatasetSourceManifest.model_validate(version.file_manifest)
    except ValidationError as exc:
        raise ReconciliationError("Registered manifest is invalid") from exc
    encoded = json.dumps(
        manifest.model_dump(mode="json"),
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    if (
        manifest.source_version != version.version_label
        or hashlib.sha256(encoded).hexdigest() != version.checksum
    ):
        raise ReconciliationError("Manifest does not match the dataset version")
    plan = None
    if staging_root is not None:
        try:
            plan = record_olist_quarantine(
                session, version.id, staging_root, verify_only=True
            )
        except (QuarantineConflict, QuarantinePlanError) as exc:
            raise ReconciliationError("Quarantine plan cannot be verified") from exc
    try:
        order_batch, item_batch = _require_published_olist_cohort(
            session,
            version.id,
            verified_exclusions=plan["excluded_counts"] if plan else None,
            quarantine_digest=plan["plan_sha256"] if plan else None,
        )
    except SalesDataUnavailable as exc:
        raise ReconciliationError("Published commerce cohort is not valid") from exc

    excluded_orders = (
        frozenset(plan["excluded_lines"][FILES[0]]) if plan else frozenset()
    )
    excluded_items = (
        frozenset(plan["excluded_lines"][FILES[1]]) if plan else frozenset()
    )
    source = reconcile_olist_statuses(
        manifest,
        raw_version_dir,
        excluded_order_lines=excluded_orders,
        excluded_item_lines=excluded_items,
    )
    _verify_item_relationships(session, order_batch, item_batch)
    order_lineage = aliased(ProvenanceRecord)
    item_lineage = aliased(ProvenanceRecord)
    statement = (
        select(
            Order.status,
            func.count(distinct(Order.id)),
            func.count(distinct(Order.id)).filter(OrderItem.id.is_(None)),
            func.count(OrderItem.id),
            func.coalesce(func.sum(OrderItem.price * OrderItem.quantity), 0),
        )
        .join(order_lineage, Order.provenance_id == order_lineage.id)
        .outerjoin(OrderItem, OrderItem.order_id == Order.id)
        .outerjoin(item_lineage, OrderItem.provenance_id == item_lineage.id)
        .where(order_lineage.ingestion_batch_id == order_batch)
        .group_by(Order.status)
        .order_by(Order.status)
    )
    invalid = session.scalar(
        select(Order.id)
        .join(order_lineage, Order.provenance_id == order_lineage.id)
        .outerjoin(OrderItem, OrderItem.order_id == Order.id)
        .outerjoin(item_lineage, OrderItem.provenance_id == item_lineage.id)
        .where(
            order_lineage.ingestion_batch_id == order_batch,
            (Order.currency != "BRL")
            | (
                (OrderItem.id.is_not(None))
                & (
                    (OrderItem.currency != "BRL")
                    | item_lineage.id.is_(None)
                    | item_lineage.ingestion_batch_id.is_distinct_from(item_batch)
                )
            ),
        )
        .limit(1)
    )
    if invalid is not None:
        raise ReconciliationError(
            "Canonical currency or relationship provenance mismatch"
        )
    canonical = tuple(StatusAggregate(*row) for row in session.execute(statement))
    if source != canonical:
        raise ReconciliationError(
            "Canonical aggregates do not match the verified source"
        )
    source_record = session.get(DatasetSource, version.source_id)
    review = (
        review_for_version(source_record.selection_review, str(version.id))
        if source_record
        else None
    )
    if not review:
        raise ReconciliationError("Reviewed source metadata is unavailable")
    _verify_source_rows(
        session,
        manifest,
        raw_version_dir,
        order_batch,
        item_batch,
        review.get("source_timezone"),
        excluded_orders,
        excluded_items,
    )
    return source
