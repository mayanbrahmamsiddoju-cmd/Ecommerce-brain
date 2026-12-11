"""Quarantine planning preserves staged data and rejects unsafe inputs."""

import json
from uuid import uuid4

import pytest

from app.ingestion.olist_acquisition import FILES
from app.ingestion.olist_quarantine_plan import (
    QuarantinePlanError,
    StagedInput,
    plan_olist_quarantine,
)
from app.ingestion.staging_service import _artifact_hashes


def prepare(root, rows):
    batches = {}
    for name in FILES:
        batch_id = uuid4()
        directory = root / str(batch_id)
        directory.mkdir()
        (directory / "manifest.json").write_text("{}", encoding="utf-8")
        (directory / "quarantine.jsonl").write_text("", encoding="utf-8")
        (directory / "staged.jsonl").write_text(
            "".join(
                json.dumps({"source_end_line": i + 2, "values": values}) + "\n"
                for i, values in enumerate(rows[name])
            ),
            encoding="utf-8",
        )
        batches[name] = StagedInput(
            batch_id, _artifact_hashes(root, batch_id), len(rows[name])
        )
    return batches


def sample():
    return {
        FILES[0]: [
            {"order_id": "good", "order_purchase_timestamp": "2017-02-01 12:30:00"},
            {"order_id": "overlap", "order_purchase_timestamp": "2017-02-18 23:30:00"},
            {"order_id": "gap", "order_purchase_timestamp": "2017-10-15 00:30:00"},
        ],
        FILES[1]: [{"order_id": "good"}, {"order_id": "overlap"}],
        FILES[2]: [{"order_id": "gap"}],
        FILES[3]: [{"product_id": "product"}],
    }


def test_plan_accounts_for_ambiguous_orders_and_dependents(tmp_path):
    batches = prepare(tmp_path, sample())
    plan = plan_olist_quarantine(tmp_path, batches, source_timezone="America/Sao_Paulo")
    assert [
        (row.file_name, row.source_end_line, row.reason) for row in plan.excluded
    ] == [
        (FILES[0], 3, "AMBIGUOUS_OR_NONEXISTENT_TIME"),
        (FILES[0], 4, "AMBIGUOUS_OR_NONEXISTENT_TIME"),
        (FILES[1], 3, "PARENT_ORDER_TIME_UNRESOLVED"),
        (FILES[2], 2, "PARENT_ORDER_TIME_UNRESOLVED"),
    ]
    assert dict(plan.rows_read) == dict(zip(FILES, (3, 2, 1, 1), strict=True))
    assert all(
        _artifact_hashes(tmp_path, batch.batch_id) == batch.artifact_sha256
        for batch in batches.values()
    )


def test_plan_rejects_missing_parent(tmp_path):
    rows = sample()
    rows[FILES[1]].append({"order_id": "missing"})
    with pytest.raises(QuarantinePlanError, match="missing order"):
        plan_olist_quarantine(
            tmp_path, prepare(tmp_path, rows), source_timezone="America/Sao_Paulo"
        )


def test_plan_rejects_altered_artifact(tmp_path):
    batches = prepare(tmp_path, sample())
    (tmp_path / str(batches[FILES[0]].batch_id) / "staged.jsonl").write_text(
        "", encoding="utf-8"
    )
    with pytest.raises(QuarantinePlanError, match="checksum"):
        plan_olist_quarantine(tmp_path, batches, source_timezone="America/Sao_Paulo")


def test_plan_rejects_invalid_timestamp_and_timezone(tmp_path):
    rows = sample()
    rows[FILES[0]][0]["order_purchase_timestamp"] = "not-a-timestamp"
    batches = prepare(tmp_path, rows)
    with pytest.raises(QuarantinePlanError, match="Invalid staged order timestamp"):
        plan_olist_quarantine(tmp_path, batches, source_timezone="America/Sao_Paulo")
    with pytest.raises(QuarantinePlanError, match="valid source timezone"):
        plan_olist_quarantine(tmp_path, batches, source_timezone="Not/A_Timezone")
