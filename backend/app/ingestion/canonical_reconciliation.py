"""Compare reviewed Olist publication with its checksum-verified raw source."""

import hashlib
import json
from pathlib import Path
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import distinct, func, select
from sqlalchemy.orm import Session, aliased

from app.business.sales.repository import (
    SalesDataUnavailable,
    _require_published_olist_cohort,
)
from app.database.models.canonical import Order, OrderItem
from app.database.models.ingestion import DatasetVersion
from app.database.models.lineage import ProvenanceRecord
from app.ingestion.manifests import DatasetSourceManifest
from app.ingestion.olist_reconciliation import (
    ReconciliationError,
    StatusAggregate,
    reconcile_olist_statuses,
)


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


def reconcile_published_olist(
    session: Session, *, dataset_version_id: UUID, raw_version_dir: Path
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
    try:
        order_batch, item_batch = _require_published_olist_cohort(session, version.id)
    except SalesDataUnavailable as exc:
        raise ReconciliationError("Published commerce cohort is not valid") from exc

    source = reconcile_olist_statuses(manifest, raw_version_dir)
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
    return source
