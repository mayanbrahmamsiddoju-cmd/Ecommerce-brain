"""Read-only verification of raw files against their declared checksums."""

import hashlib
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath, PureWindowsPath

from app.ingestion.manifests import DatasetSourceManifest


class VerificationStatus(StrEnum):
    VERIFIED = "VERIFIED"
    MISSING = "MISSING"
    INVALID_PATH = "INVALID_PATH"
    UNREADABLE = "UNREADABLE"
    CHECKSUM_MISMATCH = "CHECKSUM_MISMATCH"


@dataclass(frozen=True, slots=True)
class FileVerification:
    path: str
    status: VerificationStatus
    actual_sha256: str | None = None


def _resolve_file(root: Path, name: str) -> Path | None:
    # Reject both POSIX and Windows absolute paths and traversal on every platform.
    posix = PurePosixPath(name)
    windows = PureWindowsPath(name)
    if (
        "\\" in name
        or posix.is_absolute()
        or windows.is_absolute()
        or windows.drive
        or any(part in ("..", ".") for part in name.split("/"))
    ):
        return None
    try:
        candidate = root.joinpath(*posix.parts).resolve()
        if not candidate.is_relative_to(root):
            return None
        return candidate
    except (OSError, RuntimeError, ValueError):
        return None


def verify_raw_files(
    manifest: DatasetSourceManifest, raw_version_dir: Path
) -> tuple[FileVerification, ...]:
    """Verify each declared file without modifying it or approving its license.

    The caller supplies the trusted raw directory for the source version. A
    matching digest establishes only byte integrity, not rights or data quality.
    """
    root = raw_version_dir.resolve()
    results = []
    for entry in manifest.files:
        path = _resolve_file(root, entry.path)
        if path is None:
            results.append(FileVerification(entry.path, VerificationStatus.INVALID_PATH))
            continue
        try:
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
        except FileNotFoundError:
            results.append(FileVerification(entry.path, VerificationStatus.MISSING))
        except OSError:
            results.append(FileVerification(entry.path, VerificationStatus.UNREADABLE))
        else:
            status = (
                VerificationStatus.VERIFIED
                if digest == entry.sha256
                else VerificationStatus.CHECKSUM_MISMATCH
            )
            results.append(FileVerification(entry.path, status, digest))
    return tuple(results)
