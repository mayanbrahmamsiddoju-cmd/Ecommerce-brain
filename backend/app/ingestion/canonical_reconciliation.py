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
