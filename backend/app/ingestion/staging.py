"""Stage one reviewed CSV without publishing canonical business records."""

import csv
import hashlib
import io
import json
import tempfile
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from app.ingestion.catalog import DatasetSelection, SelectionStatus
from app.ingestion.raw_verification import _resolve_file
from app.ingestion.validation import valid_iso_timestamps, valid_nonnegative_decimals


class StagingError(ValueError):
    """A source could not be safely staged."""


@dataclass(frozen=True, slots=True)
class StagingResult:
    batch_id: UUID
    directory: Path
    rows_read: int
    rows_accepted: int
    rows_rejected: int


def stage_csv(
    selection: DatasetSelection,
    raw_version_dir: Path,
    file_name: str,
    staging_root: Path,
    batch_id: UUID,
    *,
    required_columns: tuple[str, ...],
    key_columns: tuple[str, ...],
    mapping_version: str,
    transform_version: str,
    dataset_version_id: UUID,
    nonnegative_decimal_columns: tuple[str, ...] = (),
    timestamp_columns: tuple[str, ...] = (),
    max_bytes: int = 256 * 1024 * 1024,
    max_rows: int = 1_000_000,
) -> StagingResult:
    """Write staged and quarantined JSONL files in a new batch directory.

    The caller must use a private, access-controlled staging directory. Both
    outputs may contain source data, including invalid rows; do not log them.
    The checksum is verified against a private snapshot before it is parsed.
    Existing batches are never overwritten, and no curated data is published.
    """
    if selection.status != SelectionStatus.SELECTED:
        raise StagingError("Source must be reviewed and selected before staging")
    if not key_columns or len(set(key_columns)) != len(key_columns):
        raise StagingError("Unique source key columns must be specified")
    if len(set(required_columns)) != len(required_columns):
        raise StagingError("Required columns must be unique")
    if len(set(nonnegative_decimal_columns)) != len(nonnegative_decimal_columns):
        raise StagingError("Decimal columns must be unique")
    if len(set(timestamp_columns)) != len(timestamp_columns):
        raise StagingError("Timestamp columns must be unique")
    if max_bytes < 1 or max_rows < 1:
        raise StagingError("Staging limits must be positive")

    manifest = selection.manifest
    entry = next((item for item in manifest.files if item.path == file_name), None)
    if entry is None:
        raise StagingError("Source file is not declared in the manifest")
    raw_root = raw_version_dir.resolve()
    output_root = staging_root.resolve()
    if output_root.is_relative_to(raw_root) or raw_root.is_relative_to(output_root):
        raise StagingError("Raw and staging directories must be separate")
    source_path = _resolve_file(raw_root, file_name)
    if source_path is None:
        raise StagingError("Invalid source path")

    try:
        output_root.mkdir(parents=True, exist_ok=True)
        target = output_root / str(batch_id)
        if target.exists():
            raise StagingError("Batch directory already exists")
        with tempfile.TemporaryDirectory(prefix=".staging-", dir=output_root) as temp:
            work = Path(temp)
            snapshot = work / "source.tmp"
            digest = hashlib.sha256()
            size = 0
            with source_path.open("rb") as source, snapshot.open("xb") as copy:
                while chunk := source.read(1024 * 1024):
                    size += len(chunk)
                    if size > max_bytes:
                        raise StagingError("Source exceeds the configured size limit")
                    digest.update(chunk)
                    copy.write(chunk)
            if digest.hexdigest() != entry.sha256:
                raise StagingError("Source checksum does not match the manifest")

            rows_read, accepted, rejected = _write_rows(
                snapshot,
                work,
                required_columns,
                key_columns,
                max_rows,
                nonnegative_decimal_columns,
                timestamp_columns,
            )
            snapshot.unlink()
            metadata = {
                "batch_id": str(batch_id),
                "dataset_version_id": str(dataset_version_id),
                "source_name": manifest.source_name,
                "source_version": manifest.source_version,
                "source_file": file_name,
                "source_sha256": entry.sha256,
                "required_columns": required_columns,
                "key_columns": key_columns,
                "mapping_version": mapping_version,
                "transform_version": transform_version,
                "rows_read": rows_read,
                "rows_accepted": accepted,
                "rows_rejected": rejected,
            }
            if nonnegative_decimal_columns:
                metadata["nonnegative_decimal_columns"] = nonnegative_decimal_columns
            if timestamp_columns:
                metadata["timestamp_columns"] = timestamp_columns
            (work / "manifest.json").write_text(
                json.dumps(metadata, ensure_ascii=False, sort_keys=True),
                encoding="utf-8",
            )
            # Rename only complete artifacts; concurrent attempts cannot replace a
            # nonempty completed batch directory on supported local filesystems.
            work.rename(target)
        return StagingResult(batch_id, target, rows_read, accepted, rejected)
    except StagingError:
        raise
    except (OSError, UnicodeError, csv.Error) as exc:
        raise StagingError("Unable to stage source CSV") from exc


def _write_rows(
    snapshot: Path,
    work: Path,
    required_columns: tuple[str, ...],
    key_columns: tuple[str, ...],
    max_rows: int,
    nonnegative_decimal_columns: tuple[str, ...],
    timestamp_columns: tuple[str, ...],
) -> tuple[int, int, int]:
    seen: set[bytes] = set()
    rows_read = accepted = rejected = 0
    with (
        snapshot.open("rb") as source,
        io.TextIOWrapper(source, encoding="utf-8-sig", newline="") as text,
        (work / "staged.jsonl").open("x", encoding="utf-8", newline="\n") as staged,
        (work / "quarantine.jsonl").open(
            "x", encoding="utf-8", newline="\n"
        ) as quarantine,
    ):
        reader = csv.reader(text, strict=True)
        header = next(reader, None)
        if not header or any(not name.strip() for name in header):
            raise StagingError("CSV requires nonempty column names")
        if len(set(header)) != len(header):
            raise StagingError("CSV column names must be unique")
        if not set(
            required_columns
            + key_columns
            + nonnegative_decimal_columns
            + timestamp_columns
        ).issubset(header):
            raise StagingError("Required or key columns are absent from the CSV")
        positions = {name: index for index, name in enumerate(header)}
        for row in reader:
            rows_read += 1
            if rows_read > max_rows:
                raise StagingError("Source exceeds the configured row limit")
            reason = None
            if len(row) != len(header):
                reason = "INVALID_ROW_WIDTH"
            elif any(not row[positions[name]].strip() for name in required_columns):
                reason = "MISSING_REQUIRED_VALUE"
            elif any(not row[positions[name]].strip() for name in key_columns):
                reason = "MISSING_SOURCE_KEY"
            elif not valid_nonnegative_decimals(
                row, positions, nonnegative_decimal_columns
            ):
                reason = "INVALID_NONNEGATIVE_DECIMAL"
            elif not valid_iso_timestamps(row, positions, timestamp_columns):
                reason = "INVALID_TIMESTAMP"
            else:
                key = [row[positions[name]] for name in key_columns]
                encoded = json.dumps(key, ensure_ascii=False, separators=(",", ":"))
                key_hash = hashlib.sha256(encoded.encode("utf-8")).digest()
                if key_hash in seen:
                    reason = "DUPLICATE_SOURCE_KEY"
                else:
                    seen.add(key_hash)
            record = {"source_end_line": reader.line_num, "values": row}
            if reason is None:
                accepted += 1
                record["values"] = dict(zip(header, row, strict=True))
                destination = staged
            else:
                rejected += 1
                record["reason"] = reason
                destination = quarantine
            destination.write(json.dumps(record, ensure_ascii=False) + "\n")
        return rows_read, accepted, rejected
