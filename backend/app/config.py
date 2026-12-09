import os

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


class ConfigurationError(Exception):
    """A required application setting is missing or invalid."""


def database_url() -> str:
    value = os.getenv("DATABASE_URL", "").strip()
    if not value:
        raise ConfigurationError("DATABASE_URL is not configured")
    try:
        url = make_url(value)
    except ArgumentError:
        raise ConfigurationError("DATABASE_URL is invalid") from None
    if url.drivername != "postgresql+psycopg" or not url.host or not url.database:
        raise ConfigurationError("DATABASE_URL must use postgresql+psycopg")
    return value
