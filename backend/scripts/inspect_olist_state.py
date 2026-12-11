"""Read-only inspection of the application ingestion catalog and migration state."""

import json

from sqlalchemy import create_engine, text

from app.config import database_url


def main() -> None:
    engine = create_engine(database_url())
    try:
        with engine.connect() as connection:
            connection.execute(text("SET TRANSACTION READ ONLY"))
            revision = (
                connection.execute(text("SELECT version_num FROM alembic_version"))
                .scalars()
                .all()
            )
            sources = (
                connection.execute(
                    text("""
                SELECT s.id, s.name, s.currency, s.selection_review,
                       v.id AS version_id, v.version_label
                FROM dataset_sources s
                JOIN dataset_versions v ON v.source_id = s.id
                WHERE s.name = 'olist_commerce'
                ORDER BY v.version_label
            """)
                )
                .mappings()
                .all()
            )
            batches = (
                connection.execute(
                    text("""
                SELECT b.id, b.dataset_version_id, b.status, b.rows_read,
                       b.rows_accepted, b.rows_rejected,
                       b.validation_summary -> 'request' ->> 'file_name' AS file_name
                FROM ingestion_batches b
                JOIN dataset_versions v ON v.id = b.dataset_version_id
                JOIN dataset_sources s ON s.id = v.source_id
                WHERE s.name = 'olist_commerce'
                ORDER BY file_name
            """)
                )
                .mappings()
                .all()
            )
            mapping_counts = (
                connection.execute(
                    text("""
                SELECT m.source_entity_type, m.review_status, count(*) AS count
                FROM source_entity_maps m
                JOIN dataset_sources s ON s.id = m.dataset_source_id
                WHERE s.name = 'olist_commerce'
                GROUP BY m.source_entity_type, m.review_status
                ORDER BY m.source_entity_type, m.review_status
            """)
                )
                .mappings()
                .all()
            )
            print(
                json.dumps(
                    {
                        "revision": revision,
                        "sources": [dict(x) for x in sources],
                        "batches": [dict(x) for x in batches],
                        "mappings": [dict(x) for x in mapping_counts],
                    },
                    default=str,
                    indent=2,
                )
            )
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
