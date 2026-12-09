import asyncio
import hashlib
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.auth.refresh_sessions import (
    RefreshStatus,
    issue_refresh_token,
    rotate_refresh_token,
)
from app.database.models.refresh_token import RefreshToken
from app.database.models.user import User
from app.main import app


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL is not set"
)
def test_expired_refresh_token_is_rejected():
    engine = create_engine(os.environ["TEST_DATABASE_URL"])
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                with Session(bind=connection) as session:
                    user = User(
                        email=f"{uuid4()}@example.com",
                        display_name="Expiry",
                        password_hash="not-used",
                        role="ANALYST",
                    )
                    session.add(user)
                    session.flush()
                    issued = issue_refresh_token(session, user.id)
                    assert issued is not None
                    digest = hashlib.sha256(issued.token.encode("ascii")).hexdigest()
                    from sqlalchemy import select

                    record = session.scalar(
                        select(RefreshToken).where(RefreshToken.token_hash == digest)
                    )
                    assert record is not None
                    record.expires_at = datetime.now(UTC) - timedelta(seconds=1)
                    session.flush()
                    assert (
                        rotate_refresh_token(session, issued.token).status
                        == RefreshStatus.INVALID
                    )
            finally:
                transaction.rollback()
    finally:
        engine.dispose()


def test_validation_errors_do_not_echo_password():
    async def request():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://test"
        ) as client:
            return await client.post(
                "/api/v1/auth/login",
                json={"email": "test@example.com", "password": "secret-" * 30},
            )

    response = asyncio.run(request())
    assert response.status_code == 422
    assert "secret-" not in response.text
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
