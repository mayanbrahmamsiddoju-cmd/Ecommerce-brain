"""Approve staged Olist source-key mappings using an authenticated ADMIN session.

This does not approve a source timezone, canonical publication, or cross-source
joins. Each batch review is committed and audited independently by the API.
"""

import argparse
from getpass import getpass
from uuid import UUID, uuid5

from fastapi.testclient import TestClient

from app.ingestion.olist_acquisition import FILES, SOURCE_NAME
from app.main import app
from scripts.stage_olist import _find_source, _response

_MAPPING_VERSION = "olist-candidate-v1"
_TRANSFORM_VERSION = "staging-v1"
_EVIDENCE = (
    "Owner approved deterministic same-source Olist identity mappings; "
    "review based on checksum-verified staged source keys and the recorded "
    "Olist commerce field and relationship review. This decision does not "
    "approve a source timezone, cross-source links, or publication."
)


def review(client: TestClient, email: str, password: str, version_id: UUID) -> None:
    """Review only the already registered, selected and staged Olist version."""
    login = _response(
        client.post("/api/v1/auth/login", json={"email": email, "password": password}),
        "Login",
        200,
    )
    headers = {"Authorization": "Bearer " + login["access_token"]}
    try:
        source_id = _find_source(client, headers)
        if source_id is None:
            raise RuntimeError("Olist source is not registered.")
        # Find the selection explicitly bound to the registered source version.
        offset = 0
        source = None
        while True:
            page = _response(
                client.get(
                    "/api/v1/ingestion/sources",
                    headers=headers,
                    params={"limit": 100, "offset": offset},
                ),
                "Source lookup",
                200,
            )
            source = next(
                (item for item in page["items"] if item["id"] == source_id), None
            )
            if source is not None:
                break
            next_offset = page["next_offset"]
            if not isinstance(next_offset, int) or next_offset <= offset:
                raise RuntimeError("Registered source is not available.")
            offset = next_offset
        selection = source.get("selection_review", {})
        versions = selection.get("versions", {})
        decision = versions.get(str(version_id))
        if decision is None and selection.get("dataset_version_id") == str(version_id):
            decision = selection
        decision = decision or {}
        if source.get("name") != SOURCE_NAME or decision.get("status") != "SELECTED":
            raise RuntimeError("The Olist dataset version is not selected.")

        # Stable staging batch IDs are scoped by immutable version and filenames.
        for filename in FILES:
            batch_id = uuid5(
                version_id, f"{_MAPPING_VERSION}:{_TRANSFORM_VERSION}:{filename}"
            )
            batch = _response(
                client.get(f"/api/v1/ingestion/batches/{batch_id}", headers=headers),
                "Batch lookup",
                200,
            )
            summary = batch.get("validation_summary", {})
            request = summary.get("request", {})
            if (
                batch.get("dataset_version_id") != str(version_id)
                or batch.get("mapping_version") != _MAPPING_VERSION
                or batch.get("transform_version") != _TRANSFORM_VERSION
                or request.get("file_name") != filename
                or summary.get("staging_completed") is not True
                or batch.get("rows_rejected") != 0
                or batch.get("rows_read") != batch.get("rows_accepted")
            ):
                raise RuntimeError(
                    f"Batch for {filename} is not fully staged and reviewable."
                )
            digest = summary.get("artifact_sha256", {}).get("staged.jsonl")
            if not isinstance(digest, str) or len(digest) != 64:
                raise RuntimeError(f"Batch for {filename} lacks a staged checksum.")
            result = _response(
                client.post(
                    f"/api/v1/ingestion/batches/{batch_id}/mapping-review",
                    headers=headers,
                    json={"staged_sha256": digest, "evidence": _EVIDENCE},
                ),
                "Mapping review",
                200,
            )
            print(
                f"{filename}: examined={result['examined']}; approved={result['approved']}"
            )
        print(
            f"Source-key review complete for version {version_id}. "
            "Canonical publication and timezone review remain separate."
        )
    finally:
        response = client.post(
            "/api/v1/auth/logout",
            headers={**headers, "X-CSRF-Token": login["csrf_token"]},
        )
        if response.status_code != 204:
            print("Warning: the refresh session could not be revoked; it will expire.")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Review staged Olist source identities"
    )
    parser.add_argument("--dataset-version-id", required=True, type=UUID)
    args = parser.parse_args()
    try:
        email = input("Admin email: ").strip()
        password = getpass("Admin password: ")
        with TestClient(app, base_url="https://localhost") as client:
            review(client, email, password, args.dataset_version_id)
    except (KeyError, TypeError, ValueError, RuntimeError) as exc:
        raise SystemExit(f"Olist mapping review did not complete: {exc}") from None


if __name__ == "__main__":
    main()
