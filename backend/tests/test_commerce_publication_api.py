"""HTTP integration coverage for audited canonical publication."""

import asyncio
import json
import os
from datetime import UTC, datetime
from uuid import uuid4, uuid5

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.database.models.audit_event import AuditEvent
from app.database.models.canonical import Product
from app.database.models.ingestion import DatasetSource, DatasetVersion, IngestionBatch
from app.database.models.lineage import SourceEntityMap
from app.database.models.user import User
from app.database.session import get_engine
from app.ingestion.olist_acquisition import FILES, SOURCE_NAME
from app.ingestion.staging_service import _artifact_hashes
from app.main import app


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL is not set"
)
def test_audited_product_publication_over_http(monkeypatch, tmp_path):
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
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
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
    source_id, version_id, batch_id, admin_id = (uuid4() for _ in range(4))
    identity = json.dumps(["product", "p1"], ensure_ascii=False, separators=(",", ":"))
    product_id = uuid5(source_id, identity)
    email = f"{admin_id}@example.com"
    version_label = f"fixture-{uuid4()}"
    directory = tmp_path / "staging" / SOURCE_NAME / str(batch_id)
    directory.mkdir(parents=True)
    (directory / "manifest.json").write_text("{}", encoding="utf-8")
    (directory / "quarantine.jsonl").write_text("", encoding="utf-8")
    (directory / "staged.jsonl").write_text(
        json.dumps({"values": {"product_id": "p1", "product_category_name": "books"}})
        + "\n",
        encoding="utf-8",
    )
    now = datetime.now(UTC)
    try:
        with Session(engine) as session:
            session.add(
                User(
                    id=admin_id,
                    email=email,
                    display_name="Admin",
                    role="ADMIN",
                    password_hash=hash_password("test-password-123"),
                )
            )
            session.add(
                DatasetSource(
                    id=source_id,
                    name=SOURCE_NAME,
                    publisher="Fixture",
                    source_url="https://example.com",
                    domain="sales",
                    license_name="test",
                    license_url="https://example.com/license",
                    attribution="test",
                    usage_restrictions="test",
                    geography="Brazil",
                    currency="BRL",
                    selection_review={
                        "dataset_version_id": str(version_id),
                        "status": "SELECTED",
                        "mapping_status": "APPROVED_FOR_PUBLICATION",
                    },
                )
            )
            session.flush()
            session.add(
                DatasetVersion(
                    id=version_id,
                    source_id=source_id,
                    version_label=version_label,
                    checksum="a" * 64,
                    file_manifest={},
                    retrieved_at=now,
                )
            )
            session.flush()
            session.add(
                IngestionBatch(
                    id=batch_id,
                    dataset_version_id=version_id,
                    status="RUNNING",
                    started_at=now,
                    rows_read=1,
                    rows_accepted=1,
                    rows_rejected=0,
                    mapping_version="fixture",
                    transform_version="fixture",
                    validation_summary={
                        "request": {
                            "file_name": FILES[3],
                            "key_columns": ["product_id"],
                        },
                        "staging_completed": True,
                        "artifact_sha256": _artifact_hashes(directory.parent, batch_id),
                    },
                )
            )
            session.add(
                SourceEntityMap(
                    dataset_source_id=source_id,
                    source_entity_type="product",
                    source_record_id="p1",
                    canonical_entity_type="product",
                    canonical_entity_id=product_id,
                    mapping_method="SOURCE_PRIMARY_KEY",
                    review_status="PENDING_REVIEW",
                )
            )
            session.commit()

        async def exercise():
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="https://test"
            ) as client:
                login = await client.post(
                    "/api/v1/auth/login",
                    json={"email": email, "password": "test-password-123"},
                )
                assert login.status_code == 200
                headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
                url = f"/api/v1/ingestion/batches/{batch_id}"
                assert (
                    await client.post(f"{url}/mapping-proposals")
                ).status_code == 401
                proposals = await client.post(
                    f"{url}/mapping-proposals", headers=headers
                )
                assert proposals.status_code == 200, proposals.text
                assert proposals.json()["examined"] == 1
                assert proposals.json()["created"] == 0
                review_body = {
                    "staged_sha256": _artifact_hashes(directory.parent, batch_id)[
                        "staged.jsonl"
                    ],
                    "evidence": "Fixture source primary key reviewed",
                }
                assert (
                    await client.post(f"{url}/mapping-review", json=review_body)
                ).status_code == 401
                reviewed = await client.post(
                    f"{url}/mapping-review", headers=headers, json=review_body
                )
                assert reviewed.status_code == 200, reviewed.text
                assert reviewed.json()["approved"] == 1
                retry_review = await client.post(
                    f"{url}/mapping-review", headers=headers, json=review_body
                )
                assert (
                    retry_review.status_code == 200
                    and retry_review.json()["approved"] == 0
                )
                validated = await client.post(f"{url}/validate", headers=headers)
                assert validated.status_code == 200, validated.text
                assert validated.json()["status"] == "VALIDATED"
                revalidated = await client.post(f"{url}/validate", headers=headers)
                assert revalidated.status_code == 200, revalidated.text
                assert revalidated.json()["status"] == "VALIDATED"
                published = await client.post(f"{url}/publish", headers=headers)
                assert published.status_code == 200, published.text
                assert published.json()["status"] == "PUBLISHED"
                retry = await client.post(f"{url}/publish", headers=headers)
                assert retry.status_code == 200 and retry.json() == published.json()

        asyncio.run(exercise())
        with Session(engine) as session:
            assert session.get(Product, product_id) is not None
            actions = session.scalars(
                select(AuditEvent.action).where(AuditEvent.resource_id == batch_id)
            ).all()
            assert actions.count("SOURCE_MAPPING_BATCH_REVIEWED") == 1
            assert actions.count("INGESTION_BATCH_VALIDATED") == 2
            assert actions.count("INGESTION_BATCH_PUBLISHED") == 1
    finally:
        get_engine().dispose()
        get_engine.cache_clear()
        engine.dispose()
