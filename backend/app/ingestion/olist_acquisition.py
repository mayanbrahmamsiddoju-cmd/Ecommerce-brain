"""Prepare a checksum-verified, restricted Olist candidate for review.

This deliberately does not select, stage, or publish the source. Only the
allowlisted files are extracted; free-text reviews and location/customer files
remain outside the prepared source until separately reviewed.
"""

import argparse
import hashlib
import json
import shutil
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

from app.ingestion.catalog import DatasetSelection
from app.ingestion.manifests import DatasetSourceManifest, SourceFile

ARCHIVE_SHA256 = "967e41e04fc306fe604e2a693f488995a8b41e5047418f8a5c8e4abd6deca784"
SOURCE_NAME = "olist_commerce"
SOURCE_VERSION = "archive-967e41e04fc3"
FILES = (
    "olist_orders_dataset.csv",
    "olist_order_items_dataset.csv",
    "olist_order_payments_dataset.csv",
    "olist_products_dataset.csv",
)
MAX_FILE_BYTES = 256 * 1024 * 1024


def prepare_candidate(
    archive: Path, raw_root: Path, manifest_root: Path, *, retrieved_at: datetime
) -> tuple[Path, Path]:
    """Extract exact bytes into a new raw version and write a pending manifest.

    The caller supplies the actual acquisition time; file modification time is
    not evidence of retrieval. Existing files are never overwritten.
    """
    if retrieved_at.tzinfo is None or retrieved_at.utcoffset() is None:
        raise ValueError("Retrieval timestamp must include a timezone")
    archive = archive.resolve(strict=True)
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != ARCHIVE_SHA256:
            raise ValueError("Archive checksum does not match the inspected version")

    source_dir = raw_root.resolve() / SOURCE_NAME
    destination = source_dir / SOURCE_VERSION
    manifest_dir = manifest_root.resolve() / SOURCE_NAME
    manifest_path = manifest_dir / f"{SOURCE_VERSION}.json"
    if destination.exists() or destination.is_symlink() or manifest_path.exists():
        raise FileExistsError("Source version or manifest already exists; do not overwrite")
    source_dir.mkdir(parents=True, exist_ok=True)
    manifest_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix=".olist-", dir=source_dir) as temporary:
        temp_dir = Path(temporary)
        records = []
        with zipfile.ZipFile(archive) as source:
            entries = source.infolist()
            for name in FILES:
                matches = [entry for entry in entries if entry.filename == name]
                if len(matches) != 1 or matches[0].is_dir():
                    raise ValueError(f"Archive must contain exactly one {name}")
                entry = matches[0]
                if entry.file_size > MAX_FILE_BYTES:
                    raise ValueError(f"Archive member exceeds size limit: {name}")
                target = temp_dir / name
                with source.open(entry) as input_file, target.open("xb") as output_file:
                    shutil.copyfileobj(input_file, output_file, length=1024 * 1024)
                with target.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                records.append(SourceFile(path=name, sha256=digest))

        manifest = DatasetSourceManifest(
            source_name=SOURCE_NAME,
            publisher="Olist",
            source_url="https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce",
            license_id="CC BY-NC-SA 4.0",
            license_url="https://creativecommons.org/licenses/by-nc-sa/4.0/",
            attribution_text="Brazilian E-Commerce Public Dataset by Olist, via Kaggle",
            usage_restrictions=(
                "Non-commercial use; attribution and applicable share-alike terms. "
                "Confirm source terms and privacy controls before selection or distribution."
            ),
            retrieved_at=retrieved_at,
            source_version=SOURCE_VERSION,
            files=tuple(records),
            geography="Brazil",
            currency="BRL",
        )
        selection = DatasetSelection(
            manifest=manifest,
            domain="sales",
            retrieval_time_basis="OPERATOR_REPORTED",
            mapping_status="PENDING_REVIEW",
            known_limitations=(
                "Source timestamps are naive; timezone semantics need review.",
                "Order identifiers and customer identifiers are pseudonymous, not anonymous guarantees.",
                "Reviews, geolocation, customer and seller files excluded pending review.",
                "No canonical mapping or publication is approved.",
            ),
        )
        # Exclusive creation prevents overwriting an independently prepared manifest.
        with manifest_path.open("x", encoding="utf-8", newline="\n") as output:
            output.write(json.dumps(selection.model_dump(mode="json"), indent=2) + "\n")
        try:
            temp_dir.rename(destination)
        except OSError:
            manifest_path.unlink()
            raise
    return destination, manifest_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare Olist files for source review")
    parser.add_argument("archive", type=Path, help="Previously downloaded Olist ZIP")
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument(
        "--retrieved-at", required=True,
        help="Actual archive retrieval time, ISO 8601 with timezone (not file mtime)",
    )
    args = parser.parse_args()
    try:
        retrieved_at = datetime.fromisoformat(args.retrieved_at)
        if retrieved_at.tzinfo is None or retrieved_at.utcoffset() is None:
            raise ValueError
    except ValueError:
        parser.error("--retrieved-at must be an ISO 8601 timestamp with timezone")
    raw, manifest = prepare_candidate(
        args.archive, args.data_root / "raw", args.data_root / "manifests",
        retrieved_at=retrieved_at,
    )
    print(f"Prepared raw source: {raw}\nPending-review manifest: {manifest}")


if __name__ == "__main__":
    main()
