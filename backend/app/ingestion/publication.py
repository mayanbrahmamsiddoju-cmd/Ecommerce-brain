"""Transaction-owned publication of reviewed Olist commerce batches.

The caller must roll back the transaction on any error. No implicit cross-source
linking, timestamp assumptions, or partial publication is permitted.
"""

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models.canonical import Order, OrderItem, Payment, Product
from app.database.models.ingestion import DatasetSource, DatasetVersion, IngestionBatch
from app.database.models.lineage import ProvenanceRecord, SourceEntityMap
from app.ingestion.catalog import review_for_version
from app.ingestion.olist_acquisition import FILES, SOURCE_NAME
from app.ingestion.olist_mapping import (
    SourceContext,
    map_order,
    map_order_item,
    map_payment,
    map_product,
)
from app.ingestion.olist_quarantine_plan import QuarantinePlanError
from app.ingestion.olist_quarantine_service import (
    QuarantineConflict,
    record_olist_quarantine,
)
from app.ingestion.staging_service import _artifact_hashes


class PublicationError(ValueError):
    """The batch cannot safely be published."""


def _source_key(*parts: str) -> str:
    """Encode composite source identities without separator collisions."""
    return json.dumps(list(parts), ensure_ascii=False, separators=(",", ":"))


def _maps(session: Session, source_id: UUID, entity_type: str) -> dict[str, UUID]:
    rows = session.scalars(
        select(SourceEntityMap).where(
            SourceEntityMap.dataset_source_id == source_id,
            SourceEntityMap.source_entity_type == entity_type,
            SourceEntityMap.canonical_entity_type == entity_type,
            SourceEntityMap.review_status == "APPROVED",
        )
    )
    return {row.source_record_id: row.canonical_entity_id for row in rows}


def _mapping_digest(mappings: dict[str, dict[str, UUID]]) -> str:
    """Bind validation to the approved identities used by publication."""
    digest = hashlib.sha256()
    for kind in sorted(mappings):
        for key, target in sorted(mappings[kind].items()):
            entry = json.dumps(
                [kind, key, str(target)], ensure_ascii=False, separators=(",", ":")
            )
            digest.update(entry.encode("utf-8"))
            digest.update(b"\n")
    return digest.hexdigest()


def _required_mappings(
    session: Session, source_id: UUID, name: str
) -> dict[str, dict[str, UUID]]:
    required = {
        FILES[0]: ("order",),
        FILES[1]: ("order", "product", "order_item"),
        FILES[2]: ("order", "payment"),
        FILES[3]: ("product",),
    }
    if name not in required:
        raise PublicationError("Unsupported source file")
    return {kind: _maps(session, source_id, kind) for kind in required[name]}


def _identity(mappings: dict[str, UUID], key: str) -> UUID:
    result = mappings.get(key)
    if result is None:
        raise PublicationError("An approved source identity mapping is missing")
    return result


def _published_targets(
    session: Session, model: type[Order] | type[Product], version_id: UUID
) -> set[tuple[UUID, str]]:
    """Fetch valid parent identities in one query, scoped to a source version."""
    statement = (
        select(model.id, ProvenanceRecord.source_record_id)
        .join(ProvenanceRecord, model.provenance_id == ProvenanceRecord.id)
        .join(IngestionBatch, ProvenanceRecord.ingestion_batch_id == IngestionBatch.id)
        .where(
            ProvenanceRecord.record_origin == "HISTORICAL",
            ProvenanceRecord.dataset_version_id == version_id,
            IngestionBatch.dataset_version_id == version_id,
            IngestionBatch.status == "PUBLISHED",
            ProvenanceRecord.source_record_id.is_not(None),
        )
    )
    if model is Order:
        statement = statement.where(Order.currency == "BRL")
    return set(session.execute(statement).tuples())


def _require_target(targets: set[tuple[UUID, str]], target_id: UUID, key: str) -> None:
    if (target_id, key) not in targets:
        raise PublicationError(
            "Referenced record is not published in this dataset version"
        )


def _quarantine(
    session: Session, batch: IngestionBatch, directory: Path
) -> tuple[str | None, set[int]]:
    """Recompute recorded exclusions from all four immutable staged artifacts."""
    metadata = batch.validation_summary.get("time_quarantine")
    if metadata is None:
        peers = session.scalars(
            select(IngestionBatch).where(
                IngestionBatch.dataset_version_id == batch.dataset_version_id
            )
        ).all()
        if any(
            peer.validation_summary.get("time_quarantine") is not None for peer in peers
        ):
            raise PublicationError("Recorded quarantine plan is incomplete")
        return None, set()
    try:
        plan = record_olist_quarantine(
            session, batch.dataset_version_id, directory.parent, verify_only=True
        )
    except (QuarantineConflict, QuarantinePlanError) as exc:
        raise PublicationError("Recorded quarantine plan is invalid or stale") from exc
    name = batch.validation_summary.get("request", {}).get("file_name")
    return plan["plan_sha256"], set(plan["excluded_lines"][name])


def validate_batch(
    session: Session, batch: IngestionBatch, staging_directory: Path
) -> None:
    """Validate publication inside a rolled-back savepoint; caller commits status."""
    version = session.get(DatasetVersion, batch.dataset_version_id)
    if version is None:
        raise PublicationError("Dataset version not found")
    source = session.scalar(
        select(DatasetSource)
        .where(DatasetSource.id == version.source_id)
        .with_for_update()
    )
    locked = session.scalar(
        select(IngestionBatch).where(IngestionBatch.id == batch.id).with_for_update()
    )
    if source is None or locked is None or locked.dataset_version_id != version.id:
        raise PublicationError("Batch not found or dataset version changed")
    if locked.status not in ("RUNNING", "VALIDATED"):
        raise PublicationError("Only staged or validated batches can be validated")

    # Trial publication exercises mapping, relationships and DB constraints.
    # Its savepoint is rolled back even when validation raises an exception.
    savepoint = session.begin_nested()
    try:
        locked.status = "VALIDATED"
        session.flush()
        _publish_batch(session, locked, staging_directory, trial=True)
    finally:
        savepoint.rollback()

    review = review_for_version(source.selection_review, str(version.id)) or {}
    plan_digest, _ = _quarantine(session, locked, staging_directory)
    locked.status = "VALIDATED"
    locked.validation_summary = {
        **locked.validation_summary,
        "canonical_validation": {
            "status": "PASSED",
            "artifact_sha256": locked.validation_summary.get("artifact_sha256"),
            "mapping_version": locked.mapping_version,
            "transform_version": locked.transform_version,
            "source_timezone": review.get("source_timezone"),
            "source_timezone_evidence": review.get("source_timezone_evidence"),
            **(
                {"quarantine_plan_sha256": plan_digest}
                if plan_digest is not None
                else {}
            ),
            "mapping_digest": _mapping_digest(
                _required_mappings(
                    session,
                    source.id,
                    locked.validation_summary["request"]["file_name"],
                )
            ),
        },
    }
    session.flush()


def publish_batch(
    session: Session, batch: IngestionBatch, staging_directory: Path
) -> None:
    """Publish in a savepoint; the caller remains responsible for committing."""
    with session.begin_nested():
        _publish_batch(session, batch, staging_directory)


def _publish_batch(
    session: Session,
    batch: IngestionBatch,
    staging_directory: Path,
    *,
    trial: bool = False,
) -> None:
    """Publish a single validated batch atomically in the caller's transaction.

    This uses only mappings approved for the same source. Composite item and
    payment identities use compact JSON arrays of their source-key components.
    Unknown-timezone orders are rejected rather than assigned a UTC instant.
    An identical published batch is a no-op; the caller commits audit separately
    in the same transaction when exposing this operation via an application API.
    """
    version = session.get(DatasetVersion, batch.dataset_version_id)
    source = (
        session.scalar(
            select(DatasetSource)
            .where(DatasetSource.id == version.source_id)
            .with_for_update()
        )
        if version
        else None
    )
    locked = session.scalar(
        select(IngestionBatch).where(IngestionBatch.id == batch.id).with_for_update()
    )
    if locked is None or version is None or locked.dataset_version_id != version.id:
        raise PublicationError("Batch not found or dataset version changed")
    if (
        version is None
        or source is None
        or source.name != SOURCE_NAME
        or source.currency != "BRL"
    ):
        raise PublicationError("Unsupported source or currency")
    review = review_for_version(source.selection_review, str(version.id))
    if (
        not review
        or review.get("status") != "SELECTED"
        or review.get("mapping_status") != "APPROVED_FOR_PUBLICATION"
    ):
        raise PublicationError("Source version is not approved for publication")
    summary = locked.validation_summary
    request = summary.get("request", {})
    name = request.get("file_name")
    if name not in FILES:
        raise PublicationError("Unsupported source file")
    if (
        summary.get("staging_completed") is not True
        or locked.rows_rejected != 0
        or locked.rows_accepted != locked.rows_read
    ):
        raise PublicationError("Batch has not passed staging validation")
    if staging_directory.name != str(locked.id):
        raise PublicationError("Staging directory does not match batch")
    if _artifact_hashes(staging_directory.parent, locked.id) != summary.get(
        "artifact_sha256"
    ):
        raise PublicationError("Staging artifact checksum mismatch")
    if locked.status not in ("VALIDATED", "PUBLISHED"):
        raise PublicationError(
            "Batch must pass canonical validation before publication"
        )
    mappings = _required_mappings(session, source.id, name)
    plan_digest, excluded_lines = _quarantine(session, locked, staging_directory)
    if not trial and summary.get("canonical_validation") != {
        "status": "PASSED",
        "artifact_sha256": summary.get("artifact_sha256"),
        "mapping_version": locked.mapping_version,
        "transform_version": locked.transform_version,
        "source_timezone": review.get("source_timezone"),
        "source_timezone_evidence": review.get("source_timezone_evidence"),
        **({"quarantine_plan_sha256": plan_digest} if plan_digest is not None else {}),
        "mapping_digest": _mapping_digest(mappings),
    }:
        raise PublicationError("Batch validation evidence is missing or stale")
    if locked.status == "PUBLISHED":
        return

    context = SourceContext(
        version.id, locked.id, locked.mapping_version, locked.transform_version
    )
    count = 0
    skipped: set[int] = set()
    published_orders = (
        _published_targets(session, Order, version.id)
        if name in (FILES[1], FILES[2])
        else set()
    )
    published_products = (
        _published_targets(session, Product, version.id) if name == FILES[1] else set()
    )
    pending: list[tuple[ProvenanceRecord, Order | OrderItem | Payment | Product]] = []

    def flush_rows() -> None:
        if not pending:
            return
        # Flush lineage before entities so their provenance foreign keys exist.
        provenance_rows = [provenance for provenance, _ in pending]
        session.add_all(provenance_rows)
        session.flush(provenance_rows)
        for provenance, entity in pending:
            entity.provenance_id = provenance.id
            session.add(entity)
        session.flush()
        pending.clear()

    with (staging_directory / "staged.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            record = json.loads(line)
            source_line = record.get("source_end_line")
            if source_line in excluded_lines:
                if source_line in skipped:
                    raise PublicationError("Duplicate excluded source line")
                skipped.add(source_line)
                continue
            values = record["values"]
            if name == FILES[0]:
                timezone = review.get("source_timezone")
                timezone_evidence = review.get("source_timezone_evidence")
                if timezone is not None and (
                    not isinstance(timezone, str)
                    or not timezone.strip()
                    or not isinstance(timezone_evidence, str)
                    or not timezone_evidence.strip()
                ):
                    raise PublicationError("Source timezone lacks review evidence")
                mapped = map_order(values, context, source_timezone=timezone)
                if mapped.purchased_at.utc_instant is None:
                    raise PublicationError("Order timestamp has no verified timezone")
                key = mapped.source_id
                entity = Order(
                    id=_identity(mappings["order"], key),
                    customer_id=None,
                    placed_at=mapped.purchased_at.utc_instant,
                    source_placed_at=mapped.purchased_at.original,
                    status=mapped.status,
                    total_amount=None,
                    currency="BRL",
                )
            elif name == FILES[1]:
                mapped = map_order_item(values, context)
                key = _source_key(mapped.order_source_id, mapped.item_source_id)
                order_id = _identity(mappings["order"], mapped.order_source_id)
                product_id = _identity(mappings["product"], mapped.product_source_id)
                _require_target(published_orders, order_id, mapped.order_source_id)
                _require_target(
                    published_products, product_id, mapped.product_source_id
                )
                entity = OrderItem(
                    id=_identity(mappings["order_item"], key),
                    order_id=order_id,
                    product_id=product_id,
                    quantity=1,
                    price=mapped.price,
                    freight=mapped.freight,
                    currency="BRL",
                )
            elif name == FILES[2]:
                mapped = map_payment(values, context)
                key = _source_key(mapped.order_source_id, mapped.payment_source_id)
                order_id = _identity(mappings["order"], mapped.order_source_id)
                _require_target(published_orders, order_id, mapped.order_source_id)
                entity = Payment(
                    id=_identity(mappings["payment"], key),
                    order_id=order_id,
                    payment_type=mapped.payment_type,
                    amount=mapped.amount,
                    currency="BRL",
                )
            else:
                mapped = map_product(values, context)
                key = mapped.source_id
                entity = Product(
                    id=_identity(mappings["product"], key),
                    name=None,
                    category=mapped.category,
                )
            provenance = ProvenanceRecord(
                record_origin="HISTORICAL",
                dataset_version_id=version.id,
                ingestion_batch_id=locked.id,
                source_record_id=key,
                mapping_version=locked.mapping_version,
                transform_version=locked.transform_version,
            )
            pending.append((provenance, entity))
            count += 1
            if len(pending) == 1000:
                flush_rows()
    flush_rows()
    if skipped != excluded_lines or count + len(skipped) != locked.rows_accepted:
        raise PublicationError("Staged row count does not match the batch")
    if _artifact_hashes(staging_directory.parent, locked.id) != summary.get(
        "artifact_sha256"
    ):
        raise PublicationError("Staging artifacts changed during publication")
    session.flush()
    locked.status = "PUBLISHED"
    locked.completed_at = datetime.now(UTC)
    session.flush()
