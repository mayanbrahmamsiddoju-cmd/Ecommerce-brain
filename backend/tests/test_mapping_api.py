import asyncio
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
from app.database.models.user import User
from app.database.session import get_engine
from app.main import app


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL is not set"
)
def test_mapping_review_api(monkeypatch):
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
    admin_id, analyst_id = uuid4(), uuid4()
    with Session(engine) as session:
        for user_id, role in ((admin_id, "ADMIN"), (analyst_id, "ANALYST")):
            session.add(
                User(
                    id=user_id,
                    email=f"{user_id}@example.com",
                    display_name=role,
                    role=role,
                    password_hash=hash_password("test-password-123"),
                )
            )
        session.commit()

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://test"
        ) as client:

            async def login(user_id):
                response = await client.post(
                    "/api/v1/auth/login",
                    json={
                        "email": f"{user_id}@example.com",
                        "password": "test-password-123",
                    },
                )
                assert response.status_code == 200
                return {"Authorization": f"Bearer {response.json()['access_token']}"}

            admin, analyst = await login(admin_id), await login(analyst_id)
            selection = {
                "manifest": {
                    "source_name": str(uuid4()),
                    "publisher": "Test",
                    "source_url": "https://example.com/data",
                    "license_id": "test",
                    "license_url": "https://example.com/license",
                    "attribution_text": "test",
                    "usage_restrictions": "test only",
                    "retrieved_at": "2025-01-01T00:00:00Z",
                    "source_version": "v1",
                    "files": [{"path": "data.csv", "sha256": "a" * 64}],
                    "geography": "Brazil",
                    "currency": "BRL",
                },
                "domain": "sales",
                "mapping_status": "pending",
            }
            source = await client.post(
                "/api/v1/ingestion/sources",
                headers=admin,
                json={"selection": selection},
            )
            assert source.status_code == 201, source.text
            url = f"/api/v1/ingestion/sources/{source.json()['source_id']}/mappings"
            body = {
                "source_entity_type": "product",
                "source_record_id": "p1",
                "canonical_entity_type": "product",
                "canonical_entity_id": str(uuid4()),
                "mapping_method": "SOURCE_PRIMARY_KEY",
            }
            assert (await client.post(url, json=body)).status_code == 401
            assert (
                await client.post(url, headers=analyst, json=body)
            ).status_code == 403
            response = await client.post(url, headers=admin, json=body)
            assert response.status_code == 200, response.text
            mapping_id = response.json()["id"]
            assert response.json()["review_status"] == "PENDING_REVIEW"
            assert (await client.post(url, headers=admin, json=body)).json()[
                "id"
            ] == mapping_id
            assert (
                await client.post(
                    url,
                    headers=admin,
                    json={**body, "canonical_entity_id": str(uuid4())},
                )
            ).status_code == 409
            assert (await client.get(url, headers=analyst)).status_code == 403
            assert any(
                item["id"] == mapping_id
                for item in (await client.get(url, headers=admin)).json()["items"]
            )
            review_url = f"/api/v1/ingestion/mappings/{mapping_id}/review"
            assert (
                await client.post(
                    review_url,
                    headers=analyst,
                    json={"approved": True, "evidence": "key"},
                )
            ).status_code == 403
            assert (
                await client.post(
                    review_url, headers=admin, json={"approved": True, "evidence": " "}
                )
            ).status_code == 422
            reviewed = await client.post(
                review_url,
                headers=admin,
                json={"approved": True, "evidence": "Documented primary key"},
            )
            assert reviewed.status_code == 200, reviewed.text
            assert reviewed.json()["review_status"] == "APPROVED"
            assert (
                await client.post(
                    review_url,
                    headers=admin,
                    json={"approved": True, "evidence": "again"},
                )
            ).status_code == 409
            return mapping_id

    try:
        mapping_id = asyncio.run(run())
        from uuid import UUID

        with Session(engine) as session:
            actions = session.scalars(
                select(AuditEvent.action).where(
                    AuditEvent.resource_id == UUID(mapping_id)
                )
            ).all()
            assert "SOURCE_MAPPING_REVIEWED" in actions
    finally:
        get_engine().dispose()
        get_engine.cache_clear()
        engine.dispose()
