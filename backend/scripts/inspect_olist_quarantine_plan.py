"""Inspect a version's potential DST exclusions without changing the catalog."""

import argparse
import json
from collections import Counter
from uuid import UUID

from sqlalchemy import create_engine, text

from app.config import database_url
from app.ingestion.olist_acquisition import FILES, SOURCE_NAME
from app.ingestion.olist_quarantine_plan import StagedInput, plan_olist_quarantine
from app.ingestion.paths import ingestion_directories


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset-version-id", required=True, type=UUID)
    args = parser.parse_args()
    engine = create_engine(database_url())
    try:
        with engine.connect() as connection:
            connection.execute(text("SET TRANSACTION READ ONLY"))
            rows = (
                connection.execute(
                    text("""
                    SELECT b.id, b.rows_accepted, b.rows_rejected, b.rows_read,
                           b.validation_summary, v.version_label, s.name
                    FROM ingestion_batches b
                    JOIN dataset_versions v ON v.id = b.dataset_version_id
                    JOIN dataset_sources s ON s.id = v.source_id
                    WHERE v.id = :version
                """),
                    {"version": args.dataset_version_id},
                )
                .mappings()
                .all()
            )
            batches = {}
            labels = set()
            for row in rows:
                summary = row["validation_summary"]
                name = summary.get("request", {}).get("file_name")
                if name not in FILES:
                    continue
                if (
                    row["name"] != SOURCE_NAME
                    or name in batches
                    or summary.get("staging_completed") is not True
                    or row["rows_rejected"] != 0
                    or row["rows_read"] != row["rows_accepted"]
                ):
                    raise ValueError("Ambiguous or incomplete Olist staged batch")
                labels.add(row["version_label"])
                batches[name] = StagedInput(
                    row["id"], summary["artifact_sha256"], row["rows_accepted"]
                )
            if len(labels) != 1:
                raise ValueError("Expected exactly one Olist version")
            _, staging = ingestion_directories(SOURCE_NAME, labels.pop())
            plan = plan_olist_quarantine(
                staging, batches, source_timezone="America/Sao_Paulo"
            )
            counts = Counter((row.file_name, row.reason) for row in plan.excluded)
            print(
                json.dumps(
                    {
                        "timezone": plan.source_timezone,
                        "timezone_basis": "owner-authorized assumption; publisher timezone unverified",
                        "rows_read": dict(plan.rows_read),
                        "potential_exclusions": [
                            {"file": name, "reason": reason, "count": count}
                            for (name, reason), count in sorted(counts.items())
                        ],
                        "persisted": False,
                    },
                    indent=2,
                )
            )
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
