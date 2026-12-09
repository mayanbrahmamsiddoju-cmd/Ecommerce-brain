import hashlib
import json

import pytest

from app.ingestion import olist_profile
from app.ingestion.profiling import ProfilingError


def test_candidate_profile_checks_raw_files_without_changing_them(
    tmp_path, monkeypatch
):
    file_name = "orders.csv"
    content = b"id,status\n1,delivered\n2,canceled\n"
    monkeypatch.setattr(
        olist_profile,
        "_PROFILE_OPTIONS",
        {file_name: {"key_columns": ("id",), "category_columns": ("status",)}},
    )
    source = olist_profile.SOURCE_NAME
    version = olist_profile.SOURCE_VERSION
    raw = tmp_path / "raw" / source / version
    raw.mkdir(parents=True)
    (raw / file_name).write_bytes(content)
    manifest_dir = tmp_path / "manifests" / source
    manifest_dir.mkdir(parents=True)
    selection = {
        "manifest": {
            "source_name": source,
            "source_version": version,
            "publisher": "Test",
            "source_url": "https://example.com/source",
            "license_id": "test",
            "license_url": "https://example.com/license",
            "attribution_text": "Test",
            "usage_restrictions": "Test only",
            "retrieved_at": "2025-01-01T00:00:00Z",
            "geography": "Brazil",
            "currency": "BRL",
            "files": [
                {"path": file_name, "sha256": hashlib.sha256(content).hexdigest()}
            ],
        },
        "domain": "sales",
        "mapping_status": "PENDING_REVIEW",
    }
    (manifest_dir / f"{version}.json").write_text(
        json.dumps(selection), encoding="utf-8"
    )
    result = olist_profile.profile_candidate(tmp_path)
    assert result["source_status"] == "PENDING_REVIEW"
    assert result["currency"] == "BRL"
    assert result["profiles"][0]["row_count"] == 2
    assert result["profiles"][0]["duplicate_key_count"] == 0
    assert (raw / file_name).read_bytes() == content
    (raw / file_name).write_bytes(b"changed")
    with pytest.raises(ProfilingError, match="checksum"):
        olist_profile.profile_candidate(tmp_path)
