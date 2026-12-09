import hashlib
from datetime import date

import pytest

from app.ingestion.manifests import DatasetSourceManifest
from app.ingestion.profiling import ProfilingError, profile_csv
from app.ingestion.raw_verification import VerificationStatus, verify_raw_files


def make_manifest(content: bytes, path: str = "data.csv") -> DatasetSourceManifest:
    return DatasetSourceManifest.model_validate(
        {
            "source_name": "test-source",
            "publisher": "Test",
            "source_url": "https://example.com/data",
            "license_id": "test-only",
            "license_url": "https://example.com/license",
            "attribution_text": "Test",
            "usage_restrictions": "Test only",
            "retrieved_at": "2025-01-01T00:00:00Z",
            "source_version": "v1",
            "files": [{"path": path, "sha256": hashlib.sha256(content).hexdigest()}],
            "geography": "Brazil",
            "currency": "BRL",
        }
    )


def test_profile_reports_aggregates_and_preserves_raw_data(tmp_path):
    content = b"id,amount,day\n1,10.50,2024-01-01\n1,,2024-01-03\n,2,bad\n"
    path = tmp_path / "data.csv"
    path.write_bytes(content)
    manifest = make_manifest(content)

    assert verify_raw_files(manifest, tmp_path)[0].status == VerificationStatus.VERIFIED
    profile = profile_csv(
        manifest, tmp_path, "data.csv", key_columns=("id",), date_columns=("day",)
    )
    assert profile.row_count == 3
    assert profile.duplicate_key_count == 1
    assert profile.missing_key_count == 1
    columns = {column.name: column for column in profile.columns}
    assert columns["amount"].null_count == 1
    assert columns["amount"].observed_types == {"decimal": 1, "integer": 1}
    assert columns["day"].date_min == date(2024, 1, 1)
    assert columns["day"].date_max == date(2024, 1, 3)
    assert columns["day"].invalid_date_count == 1
    assert path.read_bytes() == content


def test_profile_timestamps_preserves_source_calendar_date(tmp_path):
    content = (
        b"id,observed\n"
        b"1,2018-01-01 23:30:00\n"
        b"2,2018-01-02T00:30:00+14:00\n"
        b"3,2018-01-03T25:00:00\n"
        b"4,2018-01-04\n"
    )
    path = tmp_path / "data.csv"
    path.write_bytes(content)
    profile = profile_csv(
        make_manifest(content), tmp_path, "data.csv", date_columns=("observed",)
    )
    column = next(item for item in profile.columns if item.name == "observed")
    assert column.date_min == date(2018, 1, 1)
    assert column.date_max == date(2018, 1, 4)
    assert column.invalid_date_count == 1
    assert path.read_bytes() == content


def test_category_profiling_is_opt_in_and_bounded(tmp_path):
    content = b"id,status\n1,delivered\n2,cancelled\n3,delivered\n4,\n"
    (tmp_path / "data.csv").write_bytes(content)
    manifest = make_manifest(content)
    ordinary = profile_csv(manifest, tmp_path, "data.csv")
    assert all(column.category_counts is None for column in ordinary.columns)
    profile = profile_csv(manifest, tmp_path, "data.csv", category_columns=("status",))
    status = next(column for column in profile.columns if column.name == "status")
    assert status.category_counts == {"delivered": 2, "cancelled": 1}
    assert status.null_count == 1

    many = b"status\n" + b"".join(f"value-{i}\n".encode() for i in range(101))
    (tmp_path / "data.csv").write_bytes(many)
    with pytest.raises(ProfilingError, match="safe profile limits"):
        profile_csv(
            make_manifest(many), tmp_path, "data.csv", category_columns=("status",)
        )


def test_profile_treats_whitespace_only_values_as_missing(tmp_path):
    content = b"id,day,status\n , , \n1,2024-01-01,delivered\n"
    (tmp_path / "data.csv").write_bytes(content)
    profile = profile_csv(
        make_manifest(content),
        tmp_path,
        "data.csv",
        key_columns=("id",),
        date_columns=("day",),
        category_columns=("status",),
    )
    columns = {column.name: column for column in profile.columns}
    assert profile.missing_key_count == 1
    assert all(column.null_count == 1 for column in columns.values())
    assert columns["day"].invalid_date_count == 0
    assert columns["status"].category_counts == {"delivered": 1}
    assert (tmp_path / "data.csv").read_bytes() == content


def test_profile_rejects_checksum_mismatch_and_bad_width(tmp_path):
    content = b"id,value\n1,ok\n"
    path = tmp_path / "data.csv"
    path.write_bytes(b"changed")
    manifest = make_manifest(content)
    assert (
        verify_raw_files(manifest, tmp_path)[0].status
        == VerificationStatus.CHECKSUM_MISMATCH
    )
    with pytest.raises(ProfilingError, match="checksum"):
        profile_csv(manifest, tmp_path, "data.csv")

    malformed = b"id,value\n1,ok,extra\n"
    path.write_bytes(malformed)
    with pytest.raises(ProfilingError, match="invalid width"):
        profile_csv(make_manifest(malformed), tmp_path, "data.csv")


def test_profile_rejects_undeclared_unsafe_and_oversized_sources(tmp_path):
    content = b"id\n1\n2\n"
    (tmp_path / "data.csv").write_bytes(content)
    manifest = make_manifest(content)
    with pytest.raises(ProfilingError, match="not declared"):
        profile_csv(manifest, tmp_path, "other.csv")
    with pytest.raises(ProfilingError, match="row limit"):
        profile_csv(manifest, tmp_path, "data.csv", max_rows=1)
    unsafe = make_manifest(content, "../data.csv")
    assert (
        verify_raw_files(unsafe, tmp_path)[0].status == VerificationStatus.INVALID_PATH
    )
    with pytest.raises(ProfilingError, match="Invalid source path"):
        profile_csv(unsafe, tmp_path, "../data.csv")
