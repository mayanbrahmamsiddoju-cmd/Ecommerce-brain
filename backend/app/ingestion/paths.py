"""Resolve configured ingestion directories without accepting client paths."""

import os
from pathlib import Path

from app.config import ConfigurationError
from app.ingestion.raw_verification import _resolve_file


def ingestion_directories(source_name: str, version_label: str) -> tuple[Path, Path]:
    """Return raw version and staging directories under the configured data root."""
    configured = os.getenv("RAW_DATA_ROOT", "").strip()
    if not configured:
        raise ConfigurationError("RAW_DATA_ROOT is not configured")
    root = Path(configured)
    if not root.is_absolute():
        raise ConfigurationError("RAW_DATA_ROOT must be an absolute path")
    try:
        root = root.resolve()
        if not root.is_dir():
            raise ConfigurationError("RAW_DATA_ROOT must be an existing directory")
        # Source and version each occupy exactly one directory component.
        for value in (source_name, version_label):
            if (
                not value.strip()
                or value in (".", "..")
                or any(char in value for char in ("/", "\\", ":", "\x00"))
            ):
                raise ValueError("Source or version cannot be used as a directory name")
        raw_version = _resolve_file(root, f"{source_name}/{version_label}")
        staging = _resolve_file(root.parent / "staging", source_name)
        if raw_version is None or staging is None:
            raise ValueError("Unsafe ingestion directory")
        return raw_version, staging
    except (OSError, RuntimeError) as exc:
        raise ConfigurationError("Ingestion directories are unavailable") from exc
