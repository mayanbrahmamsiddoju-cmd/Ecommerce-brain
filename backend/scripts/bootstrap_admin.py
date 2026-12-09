"""Create the first administrator in an empty application database."""

from getpass import getpass
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy import select, text

from app.api.v1.users import CreateUser
from app.core.security import hash_password
from app.database.models.audit_event import AuditEvent
from app.database.models.user import User
from app.database.session import get_session


def main() -> None:
    email = input("Admin email: ")
    display_name = input("Display name: ")
    password = getpass("Password: ")
    if password != getpass("Confirm password: "):
        raise SystemExit("Passwords do not match.")
    try:
        body = CreateUser(
            email=email, display_name=display_name, password=password, role="ADMIN"
        )
    except ValidationError:
        raise SystemExit(
            "Invalid administrator details. Check the email, display name, and "
            "password requirements (12–72 characters, at most 72 UTF-8 bytes)."
        ) from None
    if not body.display_name.strip():
        raise SystemExit("Display name is required.")
    with get_session() as session:
        session.execute(text("SELECT pg_advisory_xact_lock(731502619)"))
        if session.scalar(select(User.id).limit(1)) is not None:
            raise SystemExit("Bootstrap refused: users already exist.")
        user = User(
            email=body.email,
            display_name=body.display_name.strip(),
            password_hash=hash_password(body.password),
            role="ADMIN",
        )
        session.add(user)
        session.flush()
        session.add(
            AuditEvent(
                actor_id=user.id,
                action="ADMIN_BOOTSTRAPPED",
                resource_type="USER",
                resource_id=user.id,
                request_id=str(uuid4()),
                after_data={"role": "ADMIN", "is_active": True},
            )
        )
        session.commit()
    print("Initial administrator created.")


if __name__ == "__main__":
    main()
