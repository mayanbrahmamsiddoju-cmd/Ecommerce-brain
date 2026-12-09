"""Change an active user's password using local, hidden prompts."""

from datetime import UTC, datetime
from getpass import getpass
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError

from app.core.security import hash_password, verify_password
from app.database.models.audit_event import AuditEvent
from app.database.models.refresh_token import RefreshToken
from app.database.models.user import User
from app.database.session import get_session


def main() -> None:
    email = input("Email: ").strip().lower()
    current = getpass("Current password: ")
    new = getpass("New password: ")
    if new != getpass("Confirm new password: "):
        raise SystemExit("Passwords do not match.")
    if not 12 <= len(new) <= 72 or len(new.encode("utf-8")) > 72:
        raise SystemExit(
            "Password must be 12–72 characters and at most 72 UTF-8 bytes."
        )
    if new == current:
        raise SystemExit("Choose a different password.")

    try:
        with get_session() as session:
            user = session.scalar(
                select(User).where(User.email == email).with_for_update()
            )
            if (
                user is None
                or not user.is_active
                or not verify_password(current, user.password_hash)
            ):
                raise SystemExit("Unable to authenticate the active user.")
            user.password_hash = hash_password(new)
            session.execute(
                update(RefreshToken)
                .where(
                    RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None)
                )
                .values(revoked_at=datetime.now(UTC))
            )
            session.add(
                AuditEvent(
                    actor_id=user.id,
                    action="PASSWORD_CHANGED",
                    resource_type="USER",
                    resource_id=user.id,
                    request_id=str(uuid4()),
                )
            )
            session.commit()
    except SQLAlchemyError:
        raise SystemExit("Password change failed; database unavailable.") from None
    print(
        "Password changed; refresh sessions revoked. Existing access tokens may remain valid until expiry."
    )


if __name__ == "__main__":
    main()
