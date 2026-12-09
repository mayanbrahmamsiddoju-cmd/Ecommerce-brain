"""Inspect candidate source relationships without creating or approving links."""

import csv
import hashlib
import io
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from app.ingestion.manifests import DatasetSourceManifest
from app.ingestion.raw_verification import _resolve_file


class RelationshipProfilingError(ValueError):
    """Candidate relationship evidence could not be collected safely."""


@dataclass(frozen=True, slots=True)
class RelationshipProfile:
    """Aggregate-only evidence; matching keys do not establish relationship semantics."""

    parent_file: str
    parent_column: str
    child_file: str
    child_column: str
    parent_rows: int
    parent_missing_keys: int
    parent_duplicate_keys: int
    child_rows: int
    child_missing_keys: int
    child_unmatched_keys: int


def _reader(stream: TextIO, column: str) -> tuple[csv.reader, int, int]:
    reader = csv.reader(stream, strict=True)
    header = next(reader, None)
    if not header or any(not name.strip() for name in header):
        raise RelationshipProfilingError("CSV requires nonempty column names")
    if len(set(header)) != len(header) or column not in header:
        raise RelationshipProfilingError("CSV columns are duplicate or missing")
    return reader, header.index(column), len(header)


def profile_relationship(
    manifest: DatasetSourceManifest,
    raw_version_dir: Path,
    *,
    parent_file: str,
    parent_column: str,
    child_file: str,
    child_column: str,
    max_rows: int = 1_000_000,
    max_file_bytes: int = 256 * 1024 * 1024,
) -> RelationshipProfile:
    """Count exact candidate-key matches in two verified files, read-only.

    Missing keys, duplicate parent occurrences and unmatched child rows are
    reported separately. No row values or identifiers are returned. This is
    evidence for human mapping review, not permission to join or publish data.
    The file and row limits bound memory and processing for local inspection.
    """
    if (
        not parent_column.strip()
        or not child_column.strip()
        or parent_file == child_file
        or max_rows < 1
        or max_file_bytes < 1
    ):
        raise RelationshipProfilingError("Invalid relationship profile parameters")

    root = raw_version_dir.resolve()
    entries = {entry.path: entry for entry in manifest.files}
    if parent_file not in entries or child_file not in entries:
        raise RelationshipProfilingError("Both source files must be declared")

    try:
        with ExitStack() as stack:
            streams = []
            for filename in (parent_file, child_file):
                path = _resolve_file(root, filename)
                if path is None:
                    raise RelationshipProfilingError("Invalid source path")
                source = stack.enter_context(path.open("rb"))
                source.seek(0, 2)
                if source.tell() > max_file_bytes:
                    raise RelationshipProfilingError("Source exceeds file size limit")
                source.seek(0)
                if (
                    hashlib.file_digest(source, "sha256").hexdigest()
                    != entries[filename].sha256
                ):
                    raise RelationshipProfilingError(
                        "Source checksum does not match manifest"
                    )
                source.seek(0)
                text = stack.enter_context(
                    io.TextIOWrapper(source, encoding="utf-8-sig", newline="")
                )
                streams.append((source, text, entries[filename].sha256))

            parent_reader, parent_index, parent_width = _reader(
                streams[0][1], parent_column
            )
            child_reader, child_index, child_width = _reader(
                streams[1][1], child_column
            )
            parent_rows = parent_missing = parent_duplicates = 0
            parent_keys: set[bytes] = set()
            for row in parent_reader:
                parent_rows += 1
                if parent_rows > max_rows or len(row) != parent_width:
                    raise RelationshipProfilingError("Invalid or oversized parent CSV")
                value = row[parent_index]
                if not value.strip():
                    parent_missing += 1
                    continue
                key = hashlib.sha256(value.encode("utf-8")).digest()
                if key in parent_keys:
                    parent_duplicates += 1
                else:
                    parent_keys.add(key)

            child_rows = child_missing = child_unmatched = 0
            for row in child_reader:
                child_rows += 1
                if child_rows > max_rows or len(row) != child_width:
                    raise RelationshipProfilingError("Invalid or oversized child CSV")
                value = row[child_index]
                if not value.strip():
                    child_missing += 1
                    continue
                if hashlib.sha256(value.encode("utf-8")).digest() not in parent_keys:
                    child_unmatched += 1

            # Detect changes while either file was being inspected.
            for source, text, expected in streams:
                text.seek(0)
                if hashlib.file_digest(source, "sha256").hexdigest() != expected:
                    raise RelationshipProfilingError("Source changed during profiling")
    except RelationshipProfilingError:
        raise
    except (OSError, UnicodeError, csv.Error, ValueError) as exc:
        raise RelationshipProfilingError(
            "Unable to inspect source relationship"
        ) from exc

    return RelationshipProfile(
        parent_file=parent_file,
        parent_column=parent_column,
        child_file=child_file,
        child_column=child_column,
        parent_rows=parent_rows,
        parent_missing_keys=parent_missing,
        parent_duplicate_keys=parent_duplicates,
        child_rows=child_rows,
        child_missing_keys=child_missing,
        child_unmatched_keys=child_unmatched,
    )
