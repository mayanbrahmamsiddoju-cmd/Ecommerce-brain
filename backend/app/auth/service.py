"""Authentication operations; callers own and must commit the transaction."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.refresh_sessions import (
    IssuedRefreshToken,
    RefreshStatus,
    issue_refresh_token,
    revoke_refresh_token,
    rotate_refresh_token,
)
from app.core.security import (
    AccessTokenSettings,
    create_access_token,
    hash_password,
    verify_password,
)
from app.database.models.user import User

# Perform a bcrypt check for unknown accounts as well as existing accounts.
_DUMMY_PASSWORD_HASH = hash_password("not-a-valid-account-password")


@dataclass(frozen=True, slots=True)
class AuthenticationTokens:
    user_id: UUID
    access_token: str = field(repr=False)
    refresh_token: IssuedRefreshToken = field(repr=False)


@dataclass(frozen=True, slots=True)
class RefreshResult:
    status: RefreshStatus
    tokens: AuthenticationTokens | None = field(default=None, repr=False)


def authenticate(
    session: Session, email: str, password: str, settings: AccessTokenSettings
) -> AuthenticationTokens | None:
    """Verify credentials and stage a refresh session for an active user.

    Return tokens to the client only after the caller commits successfully.
    """
    normalized_email = email.strip().lower()
    user = session.scalar(
        select(User).where(User.email == normalized_email).with_for_update()
    )
    valid_password = verify_password(
        password, user.password_hash if user is not None else _DUMMY_PASSWORD_HASH
    )
    if user is None or not user.is_active or not valid_password:
        return None

    refresh = issue_refresh_token(session, user.id)
    if refresh is None:
        return None
    user.last_login_at = datetime.now(UTC)
    return AuthenticationTokens(
        user_id=user.id,
        access_token=create_access_token(user.id, settings),
        refresh_token=refresh,
    )


def refresh_authentication(
    session: Session, token: str, settings: AccessTokenSettings
) -> RefreshResult:
    """Stage rotation; callers must also commit reuse-triggered revocation."""
    rotation = rotate_refresh_token(session, token)
    if rotation.status != RefreshStatus.OK:
        return RefreshResult(status=rotation.status)
    if rotation.user_id is None or rotation.refresh is None:
        raise RuntimeError("Successful refresh rotation is incomplete")
    return RefreshResult(
        status=RefreshStatus.OK,
        tokens=AuthenticationTokens(
            user_id=rotation.user_id,
            access_token=create_access_token(rotation.user_id, settings),
            refresh_token=rotation.refresh,
        ),
    )


def logout(session: Session, token: str, user_id: UUID) -> bool:
    """Stage revocation of the authenticated user's refresh session."""
    return revoke_refresh_token(session, token, user_id)
