"""Application-level sales queries backed by reviewed catalog metadata."""

from datetime import datetime
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.business.metrics.sales import (
    DataMode,
    MetricScope,
    RecordOrigin,
    SalesPolicy,
    SalesSummary,
)
from app.business.sales.repository import (
    SalesDataUnavailable,
    VerifiedCoverage,
    query_sales_summary,
)
from app.database.models.ingestion import DatasetSource, DatasetVersion
from app.ingestion.catalog import ReviewedSalesPolicy, review_for_version


def historical_sales_summary(
    session: Session, *, dataset_version_id: UUID, start: datetime, end: datetime
) -> SalesSummary:
    """Calculate historical sales using the selected version's reviewed policy.

    Neither the period of coverage nor the eligibility rules are accepted from
    the caller. Missing or ambiguous source metadata produces no metric.
    """
    source = session.scalar(
        select(DatasetSource)
        .join(DatasetVersion, DatasetVersion.source_id == DatasetSource.id)
        .where(DatasetVersion.id == dataset_version_id)
    )
    if source is None:
        raise SalesDataUnavailable("Reviewed source coverage is unavailable")
    review = review_for_version(source.selection_review, str(dataset_version_id))
    if not review or review.get("status") != "SELECTED" or source.currency is None:
        raise SalesDataUnavailable("Reviewed source coverage is unavailable")
    try:
        approved = ReviewedSalesPolicy.model_validate(review.get("sales_policy"))
        policy = SalesPolicy(
            approved.version,
            frozenset(approved.eligible_statuses),
            frozenset(approved.cancelled_statuses),
            frozenset(approved.other_statuses),
        )
        scope = MetricScope(
            RecordOrigin.HISTORICAL,
            source.currency,
            dataset_version_id=dataset_version_id,
        )
        coverage = VerifiedCoverage(
            scope,
            datetime.fromisoformat(review["coverage_start_utc"]),
            datetime.fromisoformat(review["coverage_end_utc"]),
            review["coverage_evidence"],
        )
    except (ValidationError, KeyError, TypeError, ValueError, AttributeError):
        raise SalesDataUnavailable(
            "Reviewed sales policy or coverage is unavailable"
        ) from None
    return query_sales_summary(
        session,
        mode=DataMode.HISTORICAL,
        scope=scope,
        start=start,
        end=end,
        policy=policy,
        coverage=coverage,
    )
