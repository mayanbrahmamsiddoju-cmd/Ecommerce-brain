"""Create pending Olist source-key mappings from verified staging artifacts."""

import json
from pathlib import Path
from uuid import UUID, uuid5

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.database.models.ingestion import DatasetSource, DatasetVersion, IngestionBatch
from app.database.models.lineage import SourceEntityMap
from app.ingestion.catalog import review_for_version
from app.ingestion.olist_acquisition import FILES, SOURCE_NAME
from app.ingestion.staging_service import _artifact_hashes


class MappingBatchError(ValueError):
    """The staged batch cannot safely produce source-key mapping proposals."""


_KEYS = {
    FILES[0]: ("order", ("order_id",)),
    FILES[1]: ("order_item", ("order_id", "order_item_id")),
    FILES[2]: ("payment", ("order_id", "payment_sequential")),
    FILES[3]: ("product", ("product_id",)),
}


def create_pending_source_mappings(
    session: Session, batch_id: UUID, staging_directory: Path
) -> tuple[int, int]:
    """Insert stable pending proposals; caller owns transaction and audit."""
    batch = session.get(IngestionBatch, batch_id)
    version = session.get(DatasetVersion, batch.dataset_version_id) if batch else None
    if version is None:
        raise MappingBatchError("Batch or dataset version not found")
    source = session.scalar(
        select(DatasetSource)
        .where(DatasetSource.id == version.source_id)
        .with_for_update()
    )
    batch = session.scalar(
        select(IngestionBatch)
        .where(IngestionBatch.id == batch_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if source is None or batch is None or batch.dataset_version_id != version.id:
        raise MappingBatchError("Batch or dataset version changed")
    review = review_for_version(source.selection_review, str(version.id))
    if source.name != SOURCE_NAME or not review or review.get("status") != "SELECTED":
        raise MappingBatchError("Source version is not selected for staging")
    summary = batch.validation_summary
    request = summary.get("request", {})
    spec = _KEYS.get(request.get("file_name"))
    if spec is None:
        raise MappingBatchError("Unsupported Olist file")
    entity_type, columns = spec
    if (
        tuple(request.get("key_columns", ())) != columns
        or summary.get("staging_completed") is not True
        or batch.status not in ("RUNNING", "VALIDATED", "PUBLISHED")
        or batch.rows_rejected != 0
        or batch.rows_read != batch.rows_accepted
    ):
        raise MappingBatchError("The batch lacks complete source-key validation")
    if staging_directory.name != str(batch_id):
        raise MappingBatchError("Staging directory does not match batch")
    expected = summary.get("artifact_sha256")
    if _artifact_hashes(staging_directory.parent, batch_id) != expected:
        raise MappingBatchError("Staging artifact checksum mismatch")

    count = inserted = 0
    seen: set[str] = set()
    pending: list[dict] = []

    def flush() -> None:
        nonlocal inserted
        if pending:
            statement = (
                insert(SourceEntityMap)
                .values(pending)
                .on_conflict_do_nothing(constraint="uq_source_entity_identity")
            )
            inserted += len(
                session.execute(statement.returning(SourceEntityMap.id)).all()
            )
            pending.clear()

    try:
        with session.begin_nested():
            with (staging_directory / "staged.jsonl").open(encoding="utf-8") as stream:
                for line in stream:
                    values = json.loads(line)["values"]
                    parts = [values[column] for column in columns]
                    if any(
                        not isinstance(value, str) or not value.strip()
                        for value in parts
                    ):
                        raise MappingBatchError("Invalid source key")
                    key = (
                        parts[0]
                        if len(parts) == 1
                        else json.dumps(
                            parts, ensure_ascii=False, separators=(",", ":")
                        )
                    )
                    if key in seen:
                        raise MappingBatchError("Duplicate source key")
                    seen.add(key)
                    identity = json.dumps(
                        [entity_type, key], ensure_ascii=False, separators=(",", ":")
                    )
                    pending.append(
                        {
                            "dataset_source_id": source.id,
                            "source_entity_type": entity_type,
                            "source_record_id": key,
                            "canonical_entity_type": entity_type,
                            "canonical_entity_id": uuid5(source.id, identity),
                            "mapping_method": "SOURCE_PRIMARY_KEY",
                            "review_status": "PENDING_REVIEW",
                        }
                    )
                    count += 1
                    if len(pending) >= 500:
                        flush()
            if count != batch.rows_accepted:
                raise MappingBatchError("Staged row count does not match batch")
            flush()
            if _artifact_hashes(staging_directory.parent, batch_id) != expected:
                raise MappingBatchError("Staging artifacts changed during mapping")
    except (KeyError, TypeError, json.JSONDecodeError) as exc:
        raise MappingBatchError("Malformed staging artifact") from exc
    return count, inserted
