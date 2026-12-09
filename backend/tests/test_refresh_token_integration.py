import hashlib
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database.models.refresh_token import RefreshToken
from app.database.models.user import User


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL is not set"
)
def test_refresh_token_constraints() -> None:
    engine = create_engine(os.environ["TEST_DATABASE_URL"])
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                with Session(bind=connection) as session:
                    user = User(
                        email=f"{uuid4()}@example.com",
                        password_hash="test-hash",
                        display_name="Test",
                        role="ANALYST",
                    )
                    session.add(user)
                    session.flush()
                    digest = hashlib.sha256(uuid4().bytes).hexdigest()
                    expiry = datetime.now(UTC) + timedelta(days=7)
                    session.add(
                        RefreshToken(
                            user_id=user.id,
                            token_hash=digest,
                            jti=uuid4(),
                            expires_at=expiry,
                        )
                    )
                    session.flush()
                    with pytest.raises(IntegrityError), session.begin_nested():
                        session.add(
                            RefreshToken(
                                user_id=user.id,
                                token_hash=digest,
                                jti=uuid4(),
                                expires_at=expiry,
                            )
                        )
                        session.flush()
                    with pytest.raises(IntegrityError), session.begin_nested():
                        session.add(
                            RefreshToken(
                                user_id=uuid4(),
                                token_hash=hashlib.sha256(uuid4().bytes).hexdigest(),
                                jti=uuid4(),
                                expires_at=expiry,
                            )
                        )
                        session.flush()
            finally:
                transaction.rollback()
    finally:
        engine.dispose()
