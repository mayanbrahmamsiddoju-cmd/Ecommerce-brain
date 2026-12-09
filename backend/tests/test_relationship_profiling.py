import hashlib
from pathlib import Path

import pytest

from app.ingestion.manifests import DatasetSourceManifest
from app.ingestion.relationship_profiling import (
    RelationshipProfilingError,
    profile_relationship,
)


def make_manifest(tmp_path: Path, parent: bytes, child: bytes) -> DatasetSourceManifest:
    (tmp_path / "parent.csv").write_bytes(parent)
    (tmp_path / "child.csv").write_bytes(child)
    return DatasetSourceManifest.model_validate(
        {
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
                {"path": "parent.csv", "sha256": hashlib.sha256(parent).hexdigest()},
                {"path": "child.csv", "sha256": hashlib.sha256(child).hexdigest()},
            ],
        }
    )


def profile(manifest, root, **kwargs):
    return profile_relationship(
        manifest,
        root,
        parent_file="parent.csv",
        parent_column="id",
        child_file="child.csv",
        child_column="ref",
        **kwargs,
    )


def test_relationship_counts_without_exposing_keys_or_changing_raw(tmp_path):
    parent = b"id\nprivate-a\nprivate-a\nprivate-b\n \n"
    child = b"ref\nprivate-a\nmissing-id\n \nprivate-b\n"
    manifest = make_manifest(tmp_path, parent, child)
    result = profile(manifest, tmp_path)
    assert (
        result.parent_rows,
        result.parent_missing_keys,
        result.parent_duplicate_keys,
    ) == (4, 1, 1)
    assert (
        result.child_rows,
        result.child_missing_keys,
        result.child_unmatched_keys,
    ) == (4, 1, 1)
    assert "private" not in repr(result)
    assert (tmp_path / "parent.csv").read_bytes() == parent
    assert (tmp_path / "child.csv").read_bytes() == child


def test_rejects_checksum_mismatch(tmp_path):
    manifest = make_manifest(tmp_path, b"id\na\n", b"ref\na\n")
    (tmp_path / "child.csv").write_bytes(b"ref\nb\n")
    with pytest.raises(RelationshipProfilingError, match="checksum"):
        profile(manifest, tmp_path)


def test_rejects_bad_width_and_row_limit(tmp_path):
    manifest = make_manifest(tmp_path, b"id\na\n", b"ref\na,extra\n")
    with pytest.raises(RelationshipProfilingError, match="Invalid or oversized"):
        profile(manifest, tmp_path)
    manifest = make_manifest(tmp_path, b"id\na\nb\n", b"ref\na\n")
    with pytest.raises(RelationshipProfilingError, match="Invalid or oversized"):
        profile(manifest, tmp_path, max_rows=1)
