import os
from contextlib import contextmanager
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.auth.refresh_sessions import issue_refresh_token
from app.core.security import hash_password, verify_password
from app.database.models.audit_event import AuditEvent
from app.database.models.refresh_token import RefreshToken
from app.database.models.user import User
from scripts import change_password


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL is not set"
)
def test_change_password_revokes_sessions_and_audits(monkeypatch):
    engine = create_engine(os.environ["TEST_DATABASE_URL"])
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                with Session(bind=connection) as setup:
                    user = User(
                        email=f"{uuid4()}@example.com",
                        display_name="Test",
                        role="ADMIN",
                        password_hash=hash_password("old-password-123"),
                    )
                    setup.add(user)
                    setup.flush()
                    user_id, email = user.id, user.email
                    issue_refresh_token(setup, user_id)
                    setup.flush()

                @contextmanager
                def test_session():
                    with Session(
                        bind=connection, join_transaction_mode="create_savepoint"
                    ) as session:
                        yield session

                monkeypatch.setattr(change_password, "get_session", test_session)
                monkeypatch.setattr("builtins.input", lambda _: email)
                passwords = iter(
                    ["wrong-password", "new-password-123", "new-password-123"]
                )
                monkeypatch.setattr(
                    change_password, "getpass", lambda _: next(passwords)
                )
                with pytest.raises(SystemExit, match="authenticate"):
                    change_password.main()
                passwords = iter(
                    ["old-password-123", "new-password-123", "new-password-123"]
                )
                monkeypatch.setattr(
                    change_password, "getpass", lambda _: next(passwords)
                )
                change_password.main()
                with Session(bind=connection) as check:
                    assert verify_password(
                        "new-password-123", check.get(User, user_id).password_hash
                    )
                    token = check.scalar(
                        select(RefreshToken).where(RefreshToken.user_id == user_id)
                    )
                    assert token.revoked_at is not None
                    event = check.scalar(
                        select(AuditEvent).where(
                            AuditEvent.resource_id == user_id,
                            AuditEvent.action == "PASSWORD_CHANGED",
                        )
                    )
                    assert event is not None and event.actor_id == user_id
            finally:
                transaction.rollback()
    finally:
        engine.dispose()
