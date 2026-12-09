from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.config import ConfigurationError
from app.core.security import (
    AccessTokenSettings,
    InvalidAccessToken,
    access_token_settings,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)


def key_pair(bits: int = 2048) -> tuple[str, str]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=bits)
    private = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    public = (
        key.public_key()
        .public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        .decode()
    )
    return private, public


@pytest.fixture(scope="module")
def settings() -> AccessTokenSettings:
    private, public = key_pair()
    return AccessTokenSettings(private_key=private, public_key=public)


def test_access_token_round_trip(settings: AccessTokenSettings) -> None:
    user_id = uuid4()
    token = create_access_token(user_id, settings)
    assert jwt.get_unverified_header(token)["alg"] == "RS256"
    assert decode_access_token(token, settings) == user_id
    assert settings.private_key not in repr(settings)


def test_wrong_key_and_algorithm_are_rejected(settings: AccessTokenSettings) -> None:
    private, public = key_pair()
    other = AccessTokenSettings(private_key=private, public_key=public)
    with pytest.raises(InvalidAccessToken):
        decode_access_token(create_access_token(uuid4(), other), settings)
    token = jwt.encode({"sub": str(uuid4())}, "a" * 32, algorithm="HS256")
    with pytest.raises(InvalidAccessToken):
        decode_access_token(token, settings)


def test_expired_and_wrong_type_tokens_are_rejected(
    settings: AccessTokenSettings,
) -> None:
    now = datetime.now(UTC)
    claims = {
        "sub": str(uuid4()),
        "jti": str(uuid4()),
        "type": "access",
        "iat": now - timedelta(minutes=16),
        "exp": now - timedelta(minutes=1),
    }
    token = jwt.encode(claims, settings.private_key, algorithm="RS256")
    with pytest.raises(InvalidAccessToken):
        decode_access_token(token, settings)
    claims.update(type="refresh", iat=now, exp=now + timedelta(minutes=15))
    token = jwt.encode(claims, settings.private_key, algorithm="RS256")
    with pytest.raises(InvalidAccessToken):
        decode_access_token(token, settings)


def test_keys_and_configuration_fail_closed(
    settings: AccessTokenSettings, monkeypatch
) -> None:
    _, other_public = key_pair()
    with pytest.raises(ConfigurationError):
        AccessTokenSettings(private_key=settings.private_key, public_key=other_public)
    private, public = key_pair(1024)
    with pytest.raises(ConfigurationError):
        AccessTokenSettings(private_key=private, public_key=public)
    with pytest.raises(ConfigurationError):
        AccessTokenSettings(private_key="", public_key="")
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    with pytest.raises(ConfigurationError):
        access_token_settings()
    monkeypatch.setenv("JWT_ALGORITHM", "RS256")
    monkeypatch.setenv("JWT_PRIVATE_KEY", settings.private_key.replace("\n", "\\n"))
    monkeypatch.setenv("JWT_PUBLIC_KEY", settings.public_key.replace("\n", "\\n"))
    assert decode_access_token(
        create_access_token(uuid4(), settings), access_token_settings()
    )


def test_password_hashing_and_input_bounds() -> None:
    hashed = hash_password("example-password")
    assert verify_password("example-password", hashed)
    assert not verify_password("wrong", hashed)
    assert not verify_password("example-password", "not-a-hash")
    with pytest.raises(ValueError):
        hash_password("x" * 73)
    assert not verify_password("x" * 73, hashed)
