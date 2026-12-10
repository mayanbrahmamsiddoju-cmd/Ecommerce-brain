"""Register and stage reviewed Olist files through the authenticated API.

Run locally with the application environment and RSA key environment loaded.
This stages data only; it never publishes canonical business records.
"""

from getpass import getpass
from pathlib import Path
from uuid import UUID, uuid5

from fastapi.testclient import TestClient

from app.ingestion.catalog import DatasetSelection, SelectionStatus
from app.ingestion.olist_acquisition import FILES, SOURCE_NAME, SOURCE_VERSION
from app.main import app

_DATA = Path(__file__).resolve().parents[2] / "data"
_MAPPING_VERSION = "olist-candidate-v1"
_TRANSFORM_VERSION = "staging-v1"
_RULES = {
    FILES[0]: {
        "key_columns": ["order_id"],
        "required_columns": ["order_status", "order_purchase_timestamp"],
        "timestamp_columns": ["order_purchase_timestamp"],
    },
    FILES[1]: {
        "key_columns": ["order_id", "order_item_id"],
        "required_columns": ["product_id", "price", "freight_value"],
        "nonnegative_decimal_columns": ["price", "freight_value"],
        "timestamp_columns": ["shipping_limit_date"],
    },
    FILES[2]: {
        "key_columns": ["order_id", "payment_sequential"],
        "required_columns": ["payment_value"],
        "nonnegative_decimal_columns": ["payment_value"],
    },
    FILES[3]: {"key_columns": ["product_id"], "required_columns": []},
}


def _response(response, operation: str, expected: int) -> dict:
    if response.status_code != expected:
        raise RuntimeError(f"{operation} failed (HTTP {response.status_code}).")
    return response.json()


def _find_source(client: TestClient, headers: dict[str, str]) -> str | None:
    matches: list[str] = []
    offset = 0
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
        matches.extend(
            item["id"] for item in page["items"] if item["name"] == SOURCE_NAME
        )
        next_offset = page["next_offset"]
        if next_offset is None:
            break
        if not isinstance(next_offset, int) or next_offset <= offset:
            raise RuntimeError("Invalid source pagination response.")
        offset = next_offset
    if len(matches) > 1:
        raise RuntimeError(
            "Multiple Olist sources exist; review the catalog before staging."
        )
    return matches[0] if matches else None


def stage(
    client: TestClient, selection: DatasetSelection, email: str, password: str
) -> None:
    """Use normal login and ADMIN authorization for every catalog operation."""
    if (
        selection.status != SelectionStatus.SELECTED
        or selection.manifest.source_name != SOURCE_NAME
        or selection.manifest.source_version != SOURCE_VERSION
        or {item.path for item in selection.manifest.files} != set(FILES)
    ):
        raise ValueError("The reviewed Olist staging manifest is required.")
    login = _response(
        client.post("/api/v1/auth/login", json={"email": email, "password": password}),
        "Login",
        200,
    )
    headers = {"Authorization": "Bearer " + login["access_token"]}
    try:
        source_id = _find_source(client, headers)
        body = {"selection": selection.model_dump(mode="json")}
        if source_id is not None:
            body["source_id"] = source_id
        registered = _response(
            client.post("/api/v1/ingestion/sources", json=body, headers=headers),
            "Source registration",
            201,
        )
        version_id = UUID(registered["dataset_version_id"])
        print(f"Registered source {registered['source_id']}; version {version_id}.")
        for filename, rules in _RULES.items():
            batch_id = uuid5(
                version_id, f"{_MAPPING_VERSION}:{_TRANSFORM_VERSION}:{filename}"
            )
            result = _response(
                client.post(
                    "/api/v1/ingestion/batches",
                    headers=headers,
                    json={
                        "batch_id": str(batch_id),
                        "dataset_version_id": str(version_id),
                        "file_name": filename,
                        "mapping_version": _MAPPING_VERSION,
                        "transform_version": _TRANSFORM_VERSION,
                        **rules,
                    },
                ),
                "Batch staging",
                200,
            )
            print(
                f"{filename}: status={result['status']}; "
                f"staging_completed={result['staging_completed']}; "
                f"read={result['rows_read']}, accepted={result['rows_accepted']}, "
                f"rejected={result['rows_rejected']}; batch={batch_id}"
            )
            if result["status"] == "FAILED" or not result["staging_completed"]:
                raise RuntimeError("Staging failed; inspect the batch before retrying.")
            if result["status"] == "QUARANTINED" or result["rows_rejected"]:
                raise RuntimeError(
                    "Batch contains quarantined rows; inspect the quality issues "
                    "before continuing."
                )
        print("Staging complete; canonical validation and publication remain pending.")
    finally:
        response = client.post(
            "/api/v1/auth/logout",
            headers={**headers, "X-CSRF-Token": login["csrf_token"]},
        )
        if response.status_code != 204:
            print("Warning: the refresh session could not be revoked; it will expire.")


def main() -> None:
    manifest = _DATA / "manifests" / SOURCE_NAME / f"{SOURCE_VERSION}.json"
    try:
        selection = DatasetSelection.model_validate_json(
            manifest.read_text(encoding="utf-8")
        )
        email = input("Admin email: ").strip()
        password = getpass("Admin password: ")
        with TestClient(app, base_url="https://localhost") as client:
            stage(client, selection, email, password)
    except (OSError, ValueError, RuntimeError) as exc:
        raise SystemExit(f"Olist staging did not complete: {exc}") from None


if __name__ == "__main__":
    main()
