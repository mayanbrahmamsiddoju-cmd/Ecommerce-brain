"""Refresh-session operations. Callers own the enclosing database transaction."""

import hashlib
import re
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models.refresh_token import RefreshToken
from app.database.models.user import User


_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}\Z")
_REFRESH_LIFETIME = timedelta(days=7)


class RefreshStatus(StrEnum):
    OK = "OK"
    INVALID = "INVALID"
    REUSED = "REUSED"


@dataclass(frozen=True, slots=True)
class IssuedRefreshToken:
    token: str = field(repr=False)
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class RotationResult:
    status: RefreshStatus
    user_id: UUID | None = None
    refresh: IssuedRefreshToken | None = field(default=None, repr=False)


def _digest(token: str) -> str | None:
    if not _TOKEN_PATTERN.fullmatch(token):
        return None
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def _lock_user(session: Session, user_id: UUID) -> User | None:
    # All issue, rotate and revoke operations lock the user before token rows.
    return session.scalar(select(User).where(User.id == user_id).with_for_update())


def _new_session(
    session: Session, user_id: UUID, now: datetime
) -> tuple[RefreshToken, IssuedRefreshToken]:
    raw = secrets.token_urlsafe(32)
    expires_at = now + _REFRESH_LIFETIME
    record = RefreshToken(
        id=uuid4(),
        user_id=user_id,
        token_hash=hashlib.sha256(raw.encode("ascii")).hexdigest(),
        jti=uuid4(),
        expires_at=expires_at,
    )
    session.add(record)
    session.flush()
    return record, IssuedRefreshToken(token=raw, expires_at=expires_at)


def issue_refresh_token(session: Session, user_id: UUID) -> IssuedRefreshToken | None:
    """Issue a session for an active user; commit before returning it to a client."""
    user = _lock_user(session, user_id)
    if user is None or not user.is_active:
        return None
    _, issued = _new_session(session, user_id, datetime.now(UTC))
    return issued


def _lock_token(session: Session, token: str) -> tuple[User, RefreshToken] | None:
    digest = _digest(token)
    if digest is None:
        return None
    user_id = session.scalar(
        select(RefreshToken.user_id).where(RefreshToken.token_hash == digest)
    )
    if user_id is None:
        return None
    user = _lock_user(session, user_id)
    if user is None:
        return None
    record = session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == digest).with_for_update()
    )
    if record is None or record.user_id != user.id:
        return None
    return user, record


def _revoke_descendants(session: Session, record: RefreshToken, now: datetime) -> None:
    """Revoke the compromised rotation chain while the owning user is locked."""
    next_id = record.replaced_by_id
    visited = {record.id}
    while next_id is not None and next_id not in visited:
        visited.add(next_id)
        descendant = session.scalar(
            select(RefreshToken)
            .where(RefreshToken.id == next_id, RefreshToken.user_id == record.user_id)
            .with_for_update()
        )
        if descendant is None:
            break
        if descendant.revoked_at is None:
            descendant.revoked_at = now
        next_id = descendant.replaced_by_id


def rotate_refresh_token(session: Session, token: str) -> RotationResult:
    """Rotate once; commit REUSED results too, to persist descendant revocation."""
    locked = _lock_token(session, token)
    if locked is None:
        return RotationResult(status=RefreshStatus.INVALID)
    user, current = locked
    now = datetime.now(UTC)
    if current.revoked_at is not None:
        if current.replaced_by_id is not None:
            _revoke_descendants(session, current, now)
            return RotationResult(status=RefreshStatus.REUSED)
        return RotationResult(status=RefreshStatus.INVALID)
    if not user.is_active or current.expires_at <= now:
        return RotationResult(status=RefreshStatus.INVALID)
    replacement, issued = _new_session(session, user.id, now)
    current.revoked_at = now
    current.replaced_by_id = replacement.id
    return RotationResult(status=RefreshStatus.OK, user_id=user.id, refresh=issued)


def revoke_refresh_token(session: Session, token: str, user_id: UUID) -> bool:
    """Revoke the specified user's session; never revoke another user's session."""
    locked = _lock_token(session, token)
    if locked is None:
        return False
    user, record = locked
    if user.id != user_id or not user.is_active or record.revoked_at is not None:
        return False
    record.revoked_at = datetime.now(UTC)
    return True
