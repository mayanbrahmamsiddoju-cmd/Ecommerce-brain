import asyncio
import hashlib
import os
from uuid import uuid4

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.database.models.audit_event import AuditEvent
from app.database.models.ingestion import IngestionBatch
from app.database.models.user import User
from app.database.session import get_engine
from app.ingestion.paths import ingestion_directories
from app.ingestion.staging_service import stage_registered_csv
from app.main import app


def test_ingestion_directory_rejects_traversal(monkeypatch, tmp_path):
    monkeypatch.setenv("RAW_DATA_ROOT", str(tmp_path))
    with pytest.raises(ValueError):
        ingestion_directories("../outside", "v1")
    with pytest.raises(ValueError):
        ingestion_directories("source", "../outside")


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL is not set"
)
def test_batch_staging_api(monkeypatch, tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    monkeypatch.setenv(
        "JWT_PRIVATE_KEY",
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode(),
    )
    monkeypatch.setenv(
        "JWT_PUBLIC_KEY",
        key.public_key()
        .public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        .decode(),
    )
    monkeypatch.delenv("JWT_PRIVATE_KEY_FILE", raising=False)
    monkeypatch.delenv("JWT_PUBLIC_KEY_FILE", raising=False)
    monkeypatch.setenv("DATABASE_URL", os.environ["TEST_DATABASE_URL"])
    raw_root = tmp_path / "raw"
    raw_root.mkdir()
    monkeypatch.setenv("RAW_DATA_ROOT", str(raw_root))
    get_engine.cache_clear()
    engine = create_engine(os.environ["TEST_DATABASE_URL"])
    admin_id = uuid4()
    admin_email = f"{admin_id}@example.com"
    analyst_email = f"{uuid4()}@example.com"
    second_admin_id = uuid4()
    second_admin_email = f"{second_admin_id}@example.com"
    with Session(engine) as session:
        for user_id, email, role in (
            (admin_id, admin_email, "ADMIN"),
            (second_admin_id, second_admin_email, "ADMIN"),
            (uuid4(), analyst_email, "ANALYST"),
        ):
            session.add(
                User(
                    id=user_id,
                    email=email,
                    display_name=role,
                    role=role,
                    password_hash=hash_password("test-password-123"),
                )
            )
        session.commit()

    source_name = f"source-{uuid4()}"
    source_dir = raw_root / source_name / "v1"
    source_dir.mkdir(parents=True)
    contents = b"id,value\n1,valid\n1,duplicate\n2,\n"
    (source_dir / "data.csv").write_bytes(contents)
    selection = {
        "manifest": {
            "source_name": source_name,
            "publisher": "Test",
            "source_url": "https://example.com/data",
            "license_id": "test",
            "license_url": "https://example.com/license",
            "attribution_text": "Test",
            "usage_restrictions": "Test only",
            "retrieved_at": "2025-01-01T00:00:00Z",
            "source_version": "v1",
            "files": [
                {"path": "data.csv", "sha256": hashlib.sha256(contents).hexdigest()}
            ],
            "geography": "Brazil",
            "currency": "BRL",
        },
        "domain": "sales",
        "mapping_status": "pending",
        "status": "SELECTED",
        "license_reviewed": True,
        "privacy_reviewed": True,
        "rationale": "Test review",
    }

    async def exercise():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://test"
        ) as client:

            async def login(email):
                response = await client.post(
                    "/api/v1/auth/login",
                    json={"email": email, "password": "test-password-123"},
                )
                assert response.status_code == 200
                return {"Authorization": f"Bearer {response.json()['access_token']}"}

            admin = await login(admin_email)
            second_admin = await login(second_admin_email)
            analyst = await login(analyst_email)
            source = await client.post(
                "/api/v1/ingestion/sources",
                headers=admin,
                json={"selection": selection},
            )
            assert source.status_code == 201, source.text
            second = {
                **selection,
                "manifest": {**selection["manifest"], "source_version": "v2"},
                "status": "PENDING_REVIEW",
                "license_reviewed": False,
                "privacy_reviewed": False,
                "rationale": None,
            }
            registered = await client.post(
                "/api/v1/ingestion/sources",
                headers=admin,
                json={"source_id": source.json()["source_id"], "selection": second},
            )
            assert registered.status_code == 201, registered.text
            blocked = await client.post(
                "/api/v1/ingestion/batches",
                headers=admin,
                json={
                    "batch_id": str(uuid4()),
                    "dataset_version_id": registered.json()["dataset_version_id"],
                    "file_name": "data.csv",
                    "required_columns": ["value"],
                    "key_columns": ["id"],
                    "mapping_version": "v1",
                    "transform_version": "v1",
                },
            )
            assert blocked.status_code == 422

            batch_id = uuid4()
            body = {
                "batch_id": str(batch_id),
                "dataset_version_id": source.json()["dataset_version_id"],
                "file_name": "data.csv",
                "required_columns": ["value"],
                "key_columns": ["id"],
                "mapping_version": "v1",
                "transform_version": "v1",
            }
            url = "/api/v1/ingestion/batches"
            assert (await client.post(url, json=body)).status_code == 401
            assert (
                await client.post(url, headers=analyst, json=body)
            ).status_code == 403
            result, concurrent = await asyncio.gather(
                client.post(url, headers=admin, json=body),
                client.post(url, headers=second_admin, json=body),
            )
            assert result.status_code == 200, result.text
            assert concurrent.status_code == 200, concurrent.text
            assert concurrent.json() == result.json()
            assert result.json() == {
                "batch_id": str(batch_id),
                "status": "QUARANTINED",
                "staging_completed": True,
                "rows_read": 3,
                "rows_accepted": 1,
                "rows_rejected": 2,
            }
            assert (
                await client.post(url, headers=admin, json=body)
            ).json() == result.json()
            assert (
                await client.post(
                    url, headers=admin, json={**body, "file_name": "other.csv"}
                )
            ).status_code == 409
            issues = await client.get(f"{url}/{batch_id}/issues", headers=admin)
            assert {issue["rule_code"] for issue in issues.json()["items"]} == {
                "DUPLICATE_SOURCE_KEY",
                "MISSING_REQUIRED_VALUE",
            }
            assert (source_dir / "data.csv").read_bytes() == contents
            decimal_id = uuid4()
            decimal_body = {
                **body,
                "batch_id": str(decimal_id),
                "nonnegative_decimal_columns": ["value"],
            }
            decimal_result = await client.post(url, headers=admin, json=decimal_body)
            assert decimal_result.status_code == 200, decimal_result.text
            assert decimal_result.json()["rows_rejected"] == 3
            decimal_issues = await client.get(
                f"{url}/{decimal_id}/issues", headers=admin
            )
            assert [item["rule_code"] for item in decimal_issues.json()["items"]].count(
                "INVALID_NONNEGATIVE_DECIMAL"
            ) == 2
            assert (
                await client.post(url, headers=admin, json=decimal_body)
            ).json() == decimal_result.json()
            assert (
                await client.post(
                    url,
                    headers=admin,
                    json={**decimal_body, "nonnegative_decimal_columns": []},
                )
            ).status_code == 409
            assert (source_dir / "data.csv").read_bytes() == contents
            artifact = (
                tmp_path / "staging" / source_name / str(batch_id) / "staged.jsonl"
            )
            original_artifact = artifact.read_bytes()
            artifact.write_bytes(b"tampered\n")
            assert (await client.post(url, headers=admin, json=body)).status_code == 409
            artifact.write_bytes(original_artifact)
            assert (await client.post(url, headers=admin, json=body)).status_code == 200
            artifact.unlink()
            assert (await client.post(url, headers=admin, json=body)).status_code == 409
            recovered_id = uuid4()
            from uuid import UUID

            with Session(engine) as session:
                staged = stage_registered_csv(
                    session,
                    batch_id=recovered_id,
                    dataset_version_id=UUID(source.json()["dataset_version_id"]),
                    raw_version_dir=source_dir,
                    staging_root=tmp_path / "staging" / source_name,
                    file_name="data.csv",
                    required_columns=("value",),
                    key_columns=("id",),
                    mapping_version="v1",
                    transform_version="v1",
                )
                assert staged.rows_rejected == 2
                session.rollback()
            recovered_body = {**body, "batch_id": str(recovered_id)}
            altered_body = {**recovered_body, "mapping_version": "v2"}
            assert (
                await client.post(url, headers=admin, json=altered_body)
            ).status_code == 409
            recovered = await client.post(url, headers=admin, json=recovered_body)
            assert recovered.status_code == 200, recovered.text
            assert recovered.json()["rows_rejected"] == 2
            assert (
                await client.post(url, headers=admin, json=recovered_body)
            ).json() == recovered.json()
            recovered_issues = await client.get(
                f"{url}/{recovered_id}/issues", headers=admin
            )
            assert len(recovered_issues.json()["items"]) == 2
            orphan_id = uuid4()
            orphan = tmp_path / "staging" / source_name / str(orphan_id)
            orphan.mkdir()
            (orphan / "manifest.json").write_text("orphan", encoding="utf-8")
            orphan_body = {**body, "batch_id": str(orphan_id)}
            assert (
                await client.post(url, headers=admin, json=orphan_body)
            ).status_code == 409
            assert (orphan / "manifest.json").read_text(encoding="utf-8") == "orphan"
            with Session(engine) as session:
                assert session.get(IngestionBatch, orphan_id) is None
            (source_dir / "data.csv").write_bytes(b"modified")
            assert (
                await client.post(url, headers=admin, json=recovered_body)
            ).status_code == 409
            (source_dir / "data.csv").unlink()
            assert (
                await client.post(url, headers=admin, json=recovered_body)
            ).status_code == 409
            (source_dir / "data.csv").write_bytes(contents)
            assert (
                await client.post(url, headers=admin, json=recovered_body)
            ).json() == recovered.json()
            (source_dir / "data.csv").write_bytes(b"modified")
            failed_body = {**body, "batch_id": str(uuid4())}
            failed = await client.post(url, headers=admin, json=failed_body)
            assert failed.status_code == 200
            assert failed.json()["status"] == "FAILED"
            assert failed.json()["staging_completed"] is False
            assert (
                await client.post(url, headers=admin, json=failed_body)
            ).status_code == 409
            (source_dir / "data.csv").write_bytes(contents)
            other_name = f"source-{uuid4()}"
            other_dir = raw_root / other_name / "v1"
            other_dir.mkdir(parents=True)
            (other_dir / "data.csv").write_bytes(contents)
            other_selection = {
                **selection,
                "manifest": {**selection["manifest"], "source_name": other_name},
            }
            other_source = await client.post(
                "/api/v1/ingestion/sources",
                headers=second_admin,
                json={"selection": other_selection},
            )
            assert other_source.status_code == 201, other_source.text
            shared_id = str(uuid4())
            first_request = {**body, "batch_id": shared_id}
            other_request = {
                **first_request,
                "dataset_version_id": other_source.json()["dataset_version_id"],
            }
            collision_results = await asyncio.gather(
                client.post(url, headers=admin, json=first_request),
                client.post(url, headers=second_admin, json=other_request),
            )
            assert sorted(response.status_code for response in collision_results) == [
                200,
                409,
            ]
            winner = next(
                response
                for response in collision_results
                if response.status_code == 200
            )
            assert winner.json()["staging_completed"] is True
            return batch_id

    try:
        batch_id = asyncio.run(exercise())
        with Session(engine) as session:
            events = session.scalars(
                select(AuditEvent).where(
                    AuditEvent.resource_id == batch_id,
                    AuditEvent.action == "INGESTION_BATCH_STAGED",
                )
            ).all()
            assert len(events) == 1
            assert events[0].actor_id in {admin_id, second_admin_id}
    finally:
        get_engine().dispose()
        get_engine.cache_clear()
        engine.dispose()
