import asyncio
import os
from uuid import uuid4

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.database.models.audit_event import AuditEvent
from app.database.models.user import User
from app.database.session import get_engine
from app.main import app


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL is not set"
)
def test_auth_flow(monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    public = (
        key.public_key()
        .public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        .decode()
    )
    monkeypatch.setenv("JWT_PRIVATE_KEY", private)
    monkeypatch.setenv("JWT_PUBLIC_KEY", public)
    monkeypatch.delenv("JWT_PRIVATE_KEY_FILE", raising=False)
    monkeypatch.delenv("JWT_PUBLIC_KEY_FILE", raising=False)
    monkeypatch.setenv("DATABASE_URL", os.environ["TEST_DATABASE_URL"])
    get_engine.cache_clear()
    engine = create_engine(os.environ["TEST_DATABASE_URL"])
    email = f"{uuid4()}@example.com"
    admin_id = uuid4()
    with Session(engine) as session:
        session.add(
            User(
                id=admin_id,
                email=email,
                display_name="Test Admin",
                password_hash=hash_password("test-password-123"),
                role="ADMIN",
            )
        )
        session.commit()

    async def exercise():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://test"
        ) as client:
            assert (
                await client.post("/api/v1/auth/register", json={})
            ).status_code == 404
            bad = await client.post(
                "/api/v1/auth/login", json={"email": email, "password": "bad-password"}
            )
            assert bad.status_code == 401
            login = await client.post(
                "/api/v1/auth/login",
                json={"email": email.upper(), "password": "test-password-123"},
            )
            assert login.status_code == 200, login.text
            assert "httponly" in login.headers["set-cookie"].lower()
            assert "secure" in login.headers["set-cookie"].lower()
            access = login.json()["access_token"]
            csrf = login.json()["csrf_token"]
            assert client.cookies.get("csrf_token") == csrf
            original = client.cookies.get("refresh_token")
            assert (
                await client.get(
                    "/api/v1/auth/me", headers={"Authorization": f"Bearer {access}"}
                )
            ).status_code == 200
            assert (await client.post("/api/v1/auth/refresh")).status_code == 403
            invalid_csrf = await client.post(
                "/api/v1/auth/refresh", headers=[(b"X-CSRF-Token", b"\xff")]
            )
            assert invalid_csrf.status_code == 403
            rotated = await client.post(
                "/api/v1/auth/refresh", headers={"X-CSRF-Token": csrf}
            )
            assert rotated.status_code == 200, rotated.text
            next_csrf = rotated.json()["csrf_token"]
            assert client.cookies.get("csrf_token") == next_csrf
            assert next_csrf != csrf
            new_token = client.cookies.get("refresh_token")
            assert original != new_token
            headers = {"Authorization": f"Bearer {rotated.json()['access_token']}"}
            created = await client.post(
                "/api/v1/users",
                headers=headers,
                json={
                    "email": f"{uuid4()}@example.com",
                    "password": "another-password-123",
                    "display_name": "Analyst",
                    "role": "ANALYST",
                },
            )
            assert created.status_code == 201, created.text
            analyst_id = created.json()["id"]
            analyst_login = await client.post(
                "/api/v1/auth/login",
                json={
                    "email": created.json()["email"],
                    "password": "another-password-123",
                },
            )
            analyst_headers = {
                "Authorization": f"Bearer {analyst_login.json()['access_token']}"
            }
            assert (
                await client.get("/api/v1/users", headers=analyst_headers)
            ).status_code == 403
            assert (
                await client.patch(
                    f"/api/v1/users/{analyst_id}",
                    headers=headers,
                    json={"is_active": False},
                )
            ).status_code == 200
            assert (
                await client.get("/api/v1/auth/me", headers=analyst_headers)
            ).status_code == 401
            client.cookies.set(
                "refresh_token", original, domain="test.local", path="/api/v1/auth"
            )
            replay = await client.post(
                "/api/v1/auth/refresh", headers={"X-CSRF-Token": csrf}
            )
            assert replay.status_code == 401
            client.cookies.set(
                "refresh_token", new_token, domain="test.local", path="/api/v1/auth"
            )
            assert (
                await client.post(
                    "/api/v1/auth/refresh", headers={"X-CSRF-Token": next_csrf}
                )
            ).status_code == 401
            login2 = await client.post(
                "/api/v1/auth/login",
                json={"email": email, "password": "test-password-123"},
            )
            logout_headers = {
                "Authorization": f"Bearer {login2.json()['access_token']}",
                "X-CSRF-Token": login2.json()["csrf_token"],
            }
            assert (
                await client.post("/api/v1/auth/logout", headers=logout_headers)
            ).status_code == 204
            assert (
                await client.post(
                    "/api/v1/auth/refresh",
                    headers={"X-CSRF-Token": login2.json()["csrf_token"]},
                )
            ).status_code == 403

    try:
        asyncio.run(exercise())
        with Session(engine) as session:
            actions = set(
                session.scalars(
                    select(AuditEvent.action).where(AuditEvent.actor_id == admin_id)
                )
            )
            assert {"LOGIN_SUCCESS", "REFRESH_OK", "LOGOUT"} <= actions
        with engine.connect() as connection:
            transaction = connection.begin()
            with pytest.raises(DBAPIError):
                connection.execute(text("UPDATE audit_events SET action = 'tampered'"))
            transaction.rollback()
    finally:
        get_engine().dispose()
        get_engine.cache_clear()
        engine.dispose()
