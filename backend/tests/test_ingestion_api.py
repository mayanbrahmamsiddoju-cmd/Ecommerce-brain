import asyncio
import copy
import os
from datetime import UTC, datetime
from uuid import UUID, uuid4

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.database.models.audit_event import AuditEvent
from app.database.models.ingestion import DataQualityIssue, IngestionBatch
from app.database.models.user import User
from app.database.session import get_engine
from app.main import app


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL is not set"
)
def test_source_registry_end_to_end(monkeypatch):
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
    get_engine.cache_clear()
    engine = create_engine(os.environ["TEST_DATABASE_URL"])
    admin_email = f"{uuid4()}@example.com"
    analyst_email = f"{uuid4()}@example.com"
    admin_id = uuid4()
    with Session(engine) as session:
        for user_id, email, role in (
            (admin_id, admin_email, "ADMIN"),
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

    selection = {
        "manifest": {
            "source_name": f"test-{uuid4()}",
            "publisher": "Test publisher",
            "source_url": "https://example.com/data",
            "license_id": "test-license",
            "license_url": "https://example.com/license",
            "attribution_text": "Test",
            "usage_restrictions": "Test only",
            "retrieved_at": "2025-01-01T00:00:00Z",
            "source_version": "v1",
            "files": [{"path": "source.csv", "sha256": "a" * 64}],
            "geography": "Brazil",
            "currency": "BRL",
        },
        "domain": "sales",
        "mapping_status": "pending review",
    }

    async def exercise():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://test"
        ) as client:
            url = "/api/v1/ingestion/sources"
            assert (await client.get(url)).status_code == 401

            async def login(email):
                result = await client.post(
                    "/api/v1/auth/login",
                    json={"email": email, "password": "test-password-123"},
                )
                assert result.status_code == 200, result.text
                return {"Authorization": f"Bearer {result.json()['access_token']}"}

            admin = await login(admin_email)
            analyst = await login(analyst_email)
            assert (await client.get(url, headers=analyst)).status_code == 403
            assert (
                await client.post(url, headers=analyst, json={"selection": selection})
            ).status_code == 403
            created = await client.post(
                url, headers=admin, json={"selection": selection}
            )
            assert created.status_code == 201, created.text
            source_id = created.json()["source_id"]
            version_id = created.json()["dataset_version_id"]
            retry = await client.post(
                url,
                headers=admin,
                json={"source_id": source_id, "selection": selection},
            )
            assert retry.status_code == 201, retry.text
            assert retry.json()["dataset_version_id"] == version_id
            changed = copy.deepcopy(selection)
            changed["manifest"]["files"][0]["sha256"] = "b" * 64
            assert (
                await client.post(
                    url,
                    headers=admin,
                    json={"source_id": source_id, "selection": changed},
                )
            ).status_code == 409
            selected = copy.deepcopy(selection)
            selected.update(
                status="SELECTED",
                license_reviewed=True,
                privacy_reviewed=True,
                rationale="Reviewed test source",
                retrieval_time_basis="FILE_MODIFICATION_TIME",
            )
            reviewed = await client.post(
                url, headers=admin, json={"source_id": source_id, "selection": selected}
            )
            assert reviewed.status_code == 201, reviewed.text
            assert reviewed.json()["dataset_version_id"] == version_id
            offset = 0
            found = False
            while True:
                listing = await client.get(
                    url, headers=admin, params={"limit": 100, "offset": offset}
                )
                assert listing.status_code == 200, listing.text
                page = listing.json()
                found = found or any(
                    item["id"] == source_id
                    and item["selection_review"]["status"] == "SELECTED"
                    and item["selection_review"]["retrieval_time_basis"]
                    == "FILE_MODIFICATION_TIME"
                    for item in page["items"]
                )
                if found or page["next_offset"] is None:
                    break
                assert page["next_offset"] > offset
                offset = page["next_offset"]
            assert found
            assert (
                await client.get(url, headers=admin, params={"limit": 101})
            ).status_code == 422
            batch_id = uuid4()
            with Session(engine) as session:
                session.add(
                    IngestionBatch(
                        id=batch_id,
                        dataset_version_id=UUID(version_id),
                        status="QUARANTINED",
                        started_at=datetime.now(UTC),
                        completed_at=datetime.now(UTC),
                        rows_read=1,
                        rows_accepted=0,
                        rows_rejected=1,
                        mapping_version="v1",
                        transform_version="v1",
                        validation_summary={"issue_counts": {"MISSING_SOURCE_KEY": 1}},
                        error_report_location="private/path",
                    )
                )
                session.flush()
                session.flush()
                session.add(
                    DataQualityIssue(
                        batch_id=batch_id,
                        severity="ERROR",
                        rule_code="MISSING_SOURCE_KEY",
                        source_row=2,
                        details={},
                        resolution_status="OPEN",
                    )
                )
                session.commit()
            batch_url = f"/api/v1/ingestion/batches/{batch_id}"
            for operation in ("validate", "publish"):
                assert (
                    await client.post(f"{batch_url}/{operation}", headers=analyst)
                ).status_code == 403
                assert (
                    await client.post(
                        f"/api/v1/ingestion/batches/{uuid4()}/{operation}",
                        headers=admin,
                    )
                ).status_code == 404
            assert (await client.get(batch_url, headers=analyst)).status_code == 403
            batch_response = await client.get(batch_url, headers=admin)
            assert batch_response.status_code == 200
            assert batch_response.json()["status"] == "QUARANTINED"
            assert "private/path" not in batch_response.text
            issue_response = await client.get(batch_url + "/issues", headers=admin)
            assert issue_response.status_code == 200
            assert (
                issue_response.json()["items"][0]["rule_code"] == "MISSING_SOURCE_KEY"
            )
            assert (
                await client.get(batch_url + "/issues", headers=analyst)
            ).status_code == 403
            assert (
                await client.get(f"/api/v1/ingestion/batches/{uuid4()}", headers=admin)
            ).status_code == 404
            invalid = copy.deepcopy(selected)
            invalid["privacy_reviewed"] = False
            assert (
                await client.post(url, headers=admin, json={"selection": invalid})
            ).status_code == 422
        return source_id

    try:
        source_id = asyncio.run(exercise())
        with Session(engine) as session:
            events = session.scalars(
                select(AuditEvent).where(
                    AuditEvent.actor_id == admin_id, AuditEvent.resource_id == source_id
                )
            ).all()
            assert any(event.action == "DATASET_REVIEW_UPDATED" for event in events)
    finally:
        get_engine().dispose()
        get_engine.cache_clear()
        engine.dispose()
