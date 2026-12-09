import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import bcrypt
import jwt

from app.config import ConfigurationError


class InvalidAccessToken(ValueError):
    """The supplied access token cannot be authenticated."""


@dataclass(frozen=True, slots=True)
class AccessTokenSettings:
    signing_key: str
    algorithm: str = "HS256"
    lifetime_minutes: int = 15

    def __post_init__(self) -> None:
        if len(self.signing_key.encode("utf-8")) < 32:
            raise ConfigurationError("JWT_SIGNING_KEY must contain at least 32 bytes")
        if self.algorithm != "HS256":
            raise ConfigurationError("JWT_ALGORITHM must be HS256")
        if not 1 <= self.lifetime_minutes <= 15:
            raise ConfigurationError("ACCESS_TOKEN_MINUTES must be between 1 and 15")


def access_token_settings() -> AccessTokenSettings:
    try:
        minutes = int(os.getenv("ACCESS_TOKEN_MINUTES") or "15")
    except ValueError:
        raise ConfigurationError("ACCESS_TOKEN_MINUTES must be an integer") from None
    return AccessTokenSettings(
        signing_key=os.getenv("JWT_SIGNING_KEY", ""),
        algorithm=os.getenv("JWT_ALGORITHM") or "HS256",
        lifetime_minutes=minutes,
    )


def hash_password(password: str) -> str:
    password_bytes = password.encode("utf-8")
    if not password_bytes or len(password_bytes) > 72:
        raise ValueError("Password must be between 1 and 72 UTF-8 bytes")
    return bcrypt.hashpw(password_bytes, bcrypt.gensalt()).decode("ascii")


def verify_password(password: str, password_hash: str) -> bool:
    password_bytes = password.encode("utf-8")
    if not password_bytes or len(password_bytes) > 72:
        return False
    try:
        return bcrypt.checkpw(password_bytes, password_hash.encode("ascii"))
    except (ValueError, TypeError, UnicodeEncodeError):
        return False


def create_access_token(user_id: UUID, settings: AccessTokenSettings) -> str:
    now = datetime.now(UTC)
    return jwt.encode(
        {
            "sub": str(user_id),
            "jti": str(uuid4()),
            "type": "access",
            "iat": now,
            "exp": now + timedelta(minutes=settings.lifetime_minutes),
        },
        settings.signing_key,
        algorithm=settings.algorithm,
    )


def decode_access_token(token: str, settings: AccessTokenSettings) -> UUID:
    try:
        claims = jwt.decode(
            token,
            settings.signing_key,
            algorithms=[settings.algorithm],
            options={"require": ["sub", "jti", "type", "iat", "exp"]},
        )
        if claims["type"] != "access":
            raise InvalidAccessToken("Invalid access token")
        user_id = UUID(claims["sub"])
        UUID(claims["jti"])
        return user_id
    except (jwt.InvalidTokenError, ValueError, TypeError, AttributeError):
        raise InvalidAccessToken("Invalid access token") from None
