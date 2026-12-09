import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database.models.user import User


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL is not set"
)
def test_user_persistence_and_constraints() -> None:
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
                    assert (
                        session.scalar(select(User).where(User.id == user.id)).email
                        == user.email
                    )
                    with pytest.raises(IntegrityError), session.begin_nested():
                        session.add(
                            User(
                                email=f"{uuid4()}@example.com",
                                password_hash="test-hash",
                                display_name="Test",
                                role="INVALID",
                            )
                        )
                        session.flush()
            finally:
                transaction.rollback()
    finally:
        engine.dispose()
