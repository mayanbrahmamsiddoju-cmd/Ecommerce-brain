import hashlib
import json
import zipfile
from datetime import UTC, datetime

import pytest

from app.ingestion import olist_acquisition

RETRIEVED_AT = datetime(2025, 1, 2, tzinfo=UTC)


def test_candidate_extraction_is_restricted_and_never_overwrites(tmp_path, monkeypatch):
    archive = tmp_path / "source.zip"
    with zipfile.ZipFile(archive, "w") as source:
        for name in olist_acquisition.FILES:
            source.writestr(name, "id,value\n1,10\n")
        source.writestr("olist_order_reviews_dataset.csv", "sensitive text")
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    monkeypatch.setattr(olist_acquisition, "ARCHIVE_SHA256", digest)

    raw, manifest_path = olist_acquisition.prepare_candidate(
        archive, tmp_path / "raw", tmp_path / "manifests", retrieved_at=RETRIEVED_AT
    )
    selection = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert selection["status"] == "PENDING_REVIEW"
    assert selection["manifest"]["currency"] == "BRL"
    assert selection["retrieval_time_basis"] == "OPERATOR_REPORTED"
    assert selection["manifest"]["retrieved_at"] == "2025-01-02T00:00:00Z"
    assert {path.name for path in raw.iterdir()} == set(olist_acquisition.FILES)
    assert not (raw / "olist_order_reviews_dataset.csv").exists()
    with pytest.raises(FileExistsError):
        olist_acquisition.prepare_candidate(
            archive, tmp_path / "raw", tmp_path / "manifests", retrieved_at=RETRIEVED_AT
        )


def test_candidate_rejects_unknown_archive(tmp_path, monkeypatch):
    archive = tmp_path / "source.zip"
    archive.write_bytes(b"not the inspected dataset")
    monkeypatch.setattr(olist_acquisition, "ARCHIVE_SHA256", "0" * 64)
    with pytest.raises(ValueError, match="checksum"):
        olist_acquisition.prepare_candidate(
            archive, tmp_path / "raw", tmp_path / "manifests", retrieved_at=RETRIEVED_AT
        )
    assert not (tmp_path / "raw").exists()


def test_candidate_rejects_naive_retrieval_time(tmp_path):
    with pytest.raises(ValueError, match="timezone"):
        olist_acquisition.prepare_candidate(
            tmp_path / "source.zip", tmp_path / "raw", tmp_path / "manifests",
            retrieved_at=datetime(2025, 1, 2),
        )
    assert not (tmp_path / "raw").exists()
