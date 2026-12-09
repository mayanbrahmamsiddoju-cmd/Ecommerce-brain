import os
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import bcrypt
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.config import ConfigurationError


class InvalidAccessToken(ValueError):
    """The supplied access token cannot be authenticated."""


@dataclass(frozen=True, slots=True)
class AccessTokenSettings:
    private_key: str = field(repr=False)
    public_key: str = field(repr=False)
    lifetime_minutes: int = 15

    def __post_init__(self) -> None:
        if not 1 <= self.lifetime_minutes <= 15:
            raise ConfigurationError("ACCESS_TOKEN_MINUTES must be between 1 and 15")
        try:
            private_key = serialization.load_pem_private_key(
                self.private_key.encode("utf-8"), password=None
            )
            public_key = serialization.load_pem_public_key(
                self.public_key.encode("utf-8")
            )
        except (ValueError, TypeError, UnicodeError):
            raise ConfigurationError("Valid RSA PEM keys are required") from None
        if not isinstance(private_key, rsa.RSAPrivateKey) or not isinstance(
            public_key, rsa.RSAPublicKey
        ):
            raise ConfigurationError("JWT keys must be RSA keys")
        if private_key.key_size < 2048 or public_key.key_size < 2048:
            raise ConfigurationError("JWT RSA keys must be at least 2048 bits")
        if private_key.public_key().public_numbers() != public_key.public_numbers():
            raise ConfigurationError("JWT RSA keys must belong to the same key pair")


def _read_key(name: str) -> str:
    value = os.getenv(name, "")
    path = os.getenv(f"{name}_FILE", "")
    if value and path:
        raise ConfigurationError(f"Configure only one of {name} or {name}_FILE")
    if path:
        try:
            return Path(path).read_text(encoding="utf-8")
        except (OSError, UnicodeError, ValueError):
            raise ConfigurationError(f"Cannot read {name}_FILE") from None
    return value.replace("\\n", "\n")


def access_token_settings() -> AccessTokenSettings:
    if (os.getenv("JWT_ALGORITHM") or "RS256") != "RS256":
        raise ConfigurationError("JWT_ALGORITHM must be RS256")
    try:
        minutes = int(os.getenv("ACCESS_TOKEN_MINUTES") or "15")
    except ValueError:
        raise ConfigurationError("ACCESS_TOKEN_MINUTES must be an integer") from None
    return AccessTokenSettings(
        private_key=_read_key("JWT_PRIVATE_KEY"),
        public_key=_read_key("JWT_PUBLIC_KEY"),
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
        settings.private_key,
        algorithm="RS256",
    )


def decode_access_token(token: str, settings: AccessTokenSettings) -> UUID:
    try:
        claims = jwt.decode(
            token,
            settings.public_key,
            algorithms=["RS256"],
            options={"require": ["sub", "jti", "type", "iat", "exp"]},
        )
        if (
            claims["type"] != "access"
            or type(claims["iat"]) is not int
            or type(claims["exp"]) is not int
            or not 0 < claims["exp"] - claims["iat"] <= 15 * 60
        ):
            raise InvalidAccessToken("Invalid access token")
        user_id = UUID(claims["sub"])
        UUID(claims["jti"])
        return user_id
    except (jwt.InvalidTokenError, ValueError, TypeError, AttributeError):
        raise InvalidAccessToken("Invalid access token") from None
