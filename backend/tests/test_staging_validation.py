import hashlib
import json
from uuid import uuid4

from app.ingestion.catalog import DatasetSelection
from app.ingestion.staging import stage_csv


def test_staging_quarantines_invalid_money_and_timestamps(tmp_path):
    content = (
        b"id,amount,observed\n"
        b"1,12.50,2018-01-01 10:30:00\n"
        b"2,-1,2018-01-01 10:30:00\n"
        b"3,NaN,2018-01-01 10:30:00\n"
        b"4,5,2018-01-01 25:30:00\n"
        b"5,0,2018-01-01T10:30:00+00:00\n"
    )
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "source.csv").write_bytes(content)
    selection = DatasetSelection.model_validate(
        {
            "manifest": {
                "source_name": "fixture",
                "publisher": "Test",
                "source_url": "https://example.com/source",
                "license_id": "test",
                "license_url": "https://example.com/license",
                "attribution_text": "Test",
                "usage_restrictions": "Test only",
                "retrieved_at": "2025-01-01T00:00:00Z",
                "source_version": "v1",
                "geography": "Brazil",
                "currency": "BRL",
                "files": [
                    {
                        "path": "source.csv",
                        "sha256": hashlib.sha256(content).hexdigest(),
                    }
                ],
            },
            "domain": "sales",
            "status": "SELECTED",
            "license_reviewed": True,
            "privacy_reviewed": True,
            "rationale": "Test fixture",
            "mapping_status": "test",
        }
    )
    result = stage_csv(
        selection,
        raw,
        "source.csv",
        tmp_path / "staging",
        uuid4(),
        required_columns=("amount", "observed"),
        key_columns=("id",),
        mapping_version="v1",
        transform_version="v1",
        dataset_version_id=uuid4(),
        nonnegative_decimal_columns=("amount",),
        timestamp_columns=("observed",),
    )
    assert (result.rows_read, result.rows_accepted, result.rows_rejected) == (5, 2, 3)
    issues = [
        json.loads(line)
        for line in (result.directory / "quarantine.jsonl").read_text().splitlines()
    ]
    assert [issue["reason"] for issue in issues] == [
        "INVALID_NONNEGATIVE_DECIMAL",
        "INVALID_NONNEGATIVE_DECIMAL",
        "INVALID_TIMESTAMP",
    ]
    manifest = json.loads((result.directory / "manifest.json").read_text())
    assert manifest["timestamp_columns"] == ["observed"]
    assert (raw / "source.csv").read_bytes() == content
