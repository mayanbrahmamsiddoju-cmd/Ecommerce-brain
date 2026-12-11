"""Read bounded, provenance-scoped sales cohorts from canonical records."""

import json
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import func, literal, select
from sqlalchemy.orm import Session, aliased

from app.business.metrics.sales import (
    DataMode,
    MetricScope,
    RecordOrigin,
    SalesItem,
    SalesOrder,
    SalesPolicy,
    SalesSummary,
    summarize_sales,
    validate_mode_scope,
)
from app.business.provenance.filters import scoped_business_records
from app.database.models.canonical import Order, OrderItem
from app.database.models.ingestion import DatasetSource, DatasetVersion, IngestionBatch
from app.database.models.lineage import ProvenanceRecord, SourceEntityMap
from app.ingestion.catalog import ReviewedSalesPolicy, review_for_version
from app.ingestion.olist_acquisition import FILES, SOURCE_NAME


@dataclass(frozen=True, slots=True)
class VerifiedCoverage:
    """A reviewed coverage interval; evidence must be established by the caller."""

    scope: MetricScope
    start: datetime
    end: datetime
    evidence_reference: str

    def __post_init__(self) -> None:
        if (
            self.start.utcoffset() is None
            or self.end.utcoffset() is None
            or self.start >= self.end
            or not self.evidence_reference.strip()
        ):
            raise ValueError("Coverage requires an aware interval and evidence")


class SalesDataUnavailable(ValueError):
    """The requested cohort cannot safely be represented as a metric."""


def _require_published_olist_cohort(
    session: Session,
    version_id: UUID,
    *,
    verified_exclusions: dict[str, int] | None = None,
    quarantine_digest: str | None = None,
) -> tuple[UUID, UUID]:
    """Return valid order and item batches; exclusions require a verified plan."""
    source = session.scalar(
        select(DatasetSource)
        .join(DatasetVersion, DatasetVersion.source_id == DatasetSource.id)
        .where(DatasetVersion.id == version_id)
    )
    if source is None or source.name != SOURCE_NAME:
        raise SalesDataUnavailable("Historical source coverage is not supported")
    review = review_for_version(source.selection_review, str(version_id))
    if (
        not review
        or review.get("status") != "SELECTED"
        or review.get("mapping_status") != "APPROVED_FOR_PUBLICATION"
    ):
        raise SalesDataUnavailable("Historical source review is unavailable")
    batches = session.scalars(
        select(IngestionBatch).where(IngestionBatch.dataset_version_id == version_id)
    ).all()
    batch_ids: list[UUID] = []
    for file_name, model, entity_type in (
        (FILES[0], Order, "order"),
        (FILES[1], OrderItem, "order_item"),
    ):
        relevant = [
            batch
            for batch in batches
            if batch.validation_summary.get("request", {}).get("file_name") == file_name
            and batch.status == "PUBLISHED"
        ]
        if len(relevant) != 1:
            raise SalesDataUnavailable(
                "Complete, unambiguous commerce publication is required"
            )
        batch = relevant[0]
        validation = batch.validation_summary.get("canonical_validation")
        if not isinstance(validation, dict) or (
            validation.get("status") != "PASSED"
            or validation.get("source_timezone") != review.get("source_timezone")
            or validation.get("source_timezone_evidence")
            != review.get("source_timezone_evidence")
            or validation.get("mapping_version") != batch.mapping_version
            or validation.get("transform_version") != batch.transform_version
            or validation.get("artifact_sha256")
            != batch.validation_summary.get("artifact_sha256")
        ):
            raise SalesDataUnavailable(
                "Published commerce validation evidence is stale"
            )
        if (
            batch.validation_summary.get("staging_completed") is not True
            or batch.rows_rejected != 0
            or batch.rows_read != batch.rows_accepted
        ):
            raise SalesDataUnavailable("Published commerce batch is incomplete")
        approved_identity = (
            select(SourceEntityMap.id)
            .where(
                SourceEntityMap.dataset_source_id == source.id,
                SourceEntityMap.source_entity_type == entity_type,
                SourceEntityMap.source_record_id == ProvenanceRecord.source_record_id,
                SourceEntityMap.canonical_entity_type == entity_type,
                SourceEntityMap.canonical_entity_id == model.id,
                SourceEntityMap.review_status == "APPROVED",
            )
            .correlate(model, ProvenanceRecord)
            .exists()
        )
        actual = session.scalar(
            select(func.count(model.id))
            .join(ProvenanceRecord, model.provenance_id == ProvenanceRecord.id)
            .where(
                ProvenanceRecord.record_origin == "HISTORICAL",
                ProvenanceRecord.dataset_version_id == version_id,
                ProvenanceRecord.ingestion_batch_id == batch.id,
                ProvenanceRecord.mapping_version == batch.mapping_version,
                ProvenanceRecord.transform_version == batch.transform_version,
                approved_identity,
            )
        )
        excluded = 0
        if (
            verified_exclusions is None
            and batch.validation_summary.get("time_quarantine") is not None
        ):
            raise SalesDataUnavailable("Quarantine plan must be verified")
        if verified_exclusions is not None:
            quarantine = batch.validation_summary.get("time_quarantine")
            excluded = verified_exclusions.get(file_name, -1)
            if (
                not isinstance(quarantine, dict)
                or not quarantine_digest
                or quarantine.get("plan_sha256") != quarantine_digest
                or validation.get("quarantine_plan_sha256") != quarantine_digest
                or type(excluded) is not int
                or excluded < 0
                or excluded > batch.rows_accepted
                or quarantine.get("rows_excluded") != excluded
            ):
                raise SalesDataUnavailable("Verified quarantine evidence is stale")
        if actual != batch.rows_accepted - excluded:
            raise SalesDataUnavailable(
                "Published commerce row counts do not match the batch"
            )
        batch_ids.append(batch.id)
    return batch_ids[0], batch_ids[1]


def _require_reviewed_coverage(
    session: Session, version_id: UUID, coverage: VerifiedCoverage, policy: SalesPolicy
) -> dict:
    """Bind historical UTC coverage to the exact reviewed dataset version."""
    row = session.execute(
        select(DatasetSource, DatasetVersion)
        .join(DatasetVersion, DatasetVersion.source_id == DatasetSource.id)
        .where(DatasetVersion.id == version_id)
    ).one_or_none()
    if row is None:
        raise SalesDataUnavailable("Reviewed source coverage is unavailable")
    source, version = row
    if source.currency != coverage.scope.currency:
        raise SalesDataUnavailable("Requested currency does not match the source")
    review = review_for_version(source.selection_review, str(version.id))
    if not review or review.get("status") != "SELECTED":
        raise SalesDataUnavailable("Reviewed source coverage is unavailable")
    try:
        approved = ReviewedSalesPolicy.model_validate(review.get("sales_policy"))
        reviewed_policy = SalesPolicy(
            approved.version,
            frozenset(approved.eligible_statuses),
            frozenset(approved.cancelled_statuses),
            frozenset(approved.other_statuses),
        )
    except (ValidationError, ValueError):
        raise SalesDataUnavailable(
            "Reviewed sales eligibility is unavailable"
        ) from None
    if policy != reviewed_policy:
        raise SalesDataUnavailable(
            "Sales eligibility does not match the reviewed policy"
        )
    try:
        start = datetime.fromisoformat(review["coverage_start_utc"])
        end = datetime.fromisoformat(review["coverage_end_utc"])
        evidence = review["coverage_evidence"]
        if (
            start.utcoffset() is None
            or end.utcoffset() is None
            or start >= end
            or not isinstance(evidence, str)
            or not evidence.strip()
            or coverage.start < start
            or coverage.end > end
            or coverage.evidence_reference != evidence
        ):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise SalesDataUnavailable("Reviewed source coverage is unavailable") from None
    return review


def query_sales_summary(
    session: Session,
    *,
    mode: DataMode,
    scope: MetricScope,
    start: datetime,
    end: datetime,
    policy: SalesPolicy,
    coverage: VerifiedCoverage,
    simulation_run_id: UUID | None = None,
    max_orders: int = 10000,
    max_items: int = 50000,
) -> SalesSummary:
    """Calculate a single currency/source/run, rejecting incomplete evidence."""
    validate_mode_scope(mode, scope, simulation_run_id)
    if start.utcoffset() is None or end.utcoffset() is None or start >= end:
        raise ValueError("Period must be an increasing timezone-aware interval")
    if coverage.scope != scope or start < coverage.start or end > coverage.end:
        raise SalesDataUnavailable(
            "Verified source coverage is unavailable for this period"
        )
    if not 1 <= max_orders <= 10000 or not 1 <= max_items <= 50000:
        raise ValueError("Cohort limits are outside the allowed range")
    historical_batches: tuple[UUID, UUID] | None = None
    timezone_review: dict = {}
    if scope.origin == RecordOrigin.HISTORICAL:
        if scope.dataset_version_id is None:
            raise SalesDataUnavailable("Historical dataset version is required")
        timezone_review = _require_reviewed_coverage(
            session, scope.dataset_version_id, coverage, policy
        )
        historical_batches = _require_published_olist_cohort(
            session, scope.dataset_version_id
        )

    # Select by provenance before checking currency so invalid rows cannot vanish.
    order_origin = scoped_business_records(
        Order.provenance_id,
        literal(scope.currency),
        mode=mode,
        scope=scope,
        simulation_run_id=simulation_run_id,
    )
    if historical_batches is not None:
        order_provenance = aliased(ProvenanceRecord)
        unexpected_order = session.scalar(
            select(Order.id)
            .join(order_provenance, Order.provenance_id == order_provenance.id)
            .where(
                order_origin,
                order_provenance.ingestion_batch_id != historical_batches[0],
            )
            .limit(1)
        )
        if unexpected_order is not None:
            raise SalesDataUnavailable(
                "Order provenance does not match the commerce batch"
            )
    missing_time = session.scalar(
        select(Order.id).where(order_origin, Order.placed_at.is_(None)).limit(1)
    )
    if missing_time is not None:
        raise SalesDataUnavailable("Scoped orders contain unverified timestamps")
    orders = session.scalars(
        select(Order)
        .where(order_origin, Order.placed_at >= start, Order.placed_at < end)
        .order_by(Order.placed_at, Order.id)
        .limit(max_orders + 1)
    ).all()
    if len(orders) > max_orders:
        raise SalesDataUnavailable("Sales cohort exceeds the configured limit")
    if any(order.currency != scope.currency for order in orders):
        raise SalesDataUnavailable("Order currency does not match its provenance scope")

    grouped: dict[UUID, list[SalesItem]] = {order.id: [] for order in orders}
    if grouped:
        item_scope = scoped_business_records(
            OrderItem.provenance_id,
            OrderItem.currency,
            mode=mode,
            scope=scope,
            simulation_run_id=simulation_run_id,
        )
        if historical_batches is not None:
            item_scope = item_scope & (
                select(ProvenanceRecord.id)
                .where(
                    ProvenanceRecord.id == OrderItem.provenance_id,
                    ProvenanceRecord.ingestion_batch_id == historical_batches[1],
                )
                .exists()
            )
        item_lineage = aliased(ProvenanceRecord)
        parent_lineage = aliased(ProvenanceRecord)
        rows = session.execute(
            select(
                OrderItem,
                item_scope.label("in_scope"),
                item_lineage.source_record_id,
                parent_lineage.source_record_id,
            )
            .join(item_lineage, OrderItem.provenance_id == item_lineage.id)
            .join(Order, OrderItem.order_id == Order.id)
            .join(parent_lineage, Order.provenance_id == parent_lineage.id)
            .where(OrderItem.order_id.in_(grouped))
            .order_by(OrderItem.order_id, OrderItem.id)
            .limit(max_items + 1)
        ).all()
        if len(rows) > max_items:
            raise SalesDataUnavailable("Sales items exceed the configured limit")
        for item, in_scope, item_key, order_key in rows:
            if not in_scope:
                raise SalesDataUnavailable("Order item currency or provenance mismatch")
            if historical_batches is not None:
                try:
                    parts = json.loads(item_key)
                except (TypeError, ValueError):
                    raise SalesDataUnavailable(
                        "Invalid order item source identity"
                    ) from None
                if (
                    not isinstance(parts, list)
                    or len(parts) != 2
                    or not all(isinstance(part, str) and part.strip() for part in parts)
                    or parts[0] != order_key
                ):
                    raise SalesDataUnavailable(
                        "Order item source relationship mismatch"
                    )
            grouped[item.order_id].append(
                SalesItem(item.id, item.order_id, scope, item.price * item.quantity)
            )
    cohort = tuple(
        SalesOrder(
            order.id, scope, order.placed_at, order.status, tuple(grouped[order.id])
        )
        for order in orders
    )
    result = summarize_sales(
        cohort,
        scope=scope,
        start=start,
        end=end,
        policy=policy,
        coverage_confirmed=True,
    )
    return replace(
        result,
        coverage_start=coverage.start,
        coverage_end=coverage.end,
        coverage_evidence=coverage.evidence_reference,
        source_timezone=timezone_review.get("source_timezone"),
        source_timezone_evidence=timezone_review.get("source_timezone_evidence"),
    )
