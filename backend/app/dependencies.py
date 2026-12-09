from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.exc import SQLAlchemyError

from app.config import ConfigurationError
from app.core.exceptions import ApiError
from app.core.permissions import Permission, Principal, Role, has_permission
from app.core.security import (
    InvalidAccessToken,
    access_token_settings,
    decode_access_token,
)
from app.database.models.user import User
from app.database.session import get_session

bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    id: UUID
    email: str
    display_name: str
    role: Role


def current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> AuthenticatedUser:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise ApiError(401, "AUTHENTICATION_REQUIRED", "Authentication is required.")
    try:
        user_id = decode_access_token(credentials.credentials, access_token_settings())
        with get_session() as session:
            user = session.get(User, user_id)
            if user is None or not user.is_active:
                raise ApiError(
                    401, "AUTHENTICATION_REQUIRED", "Authentication is required."
                )
            return AuthenticatedUser(
                id=user.id,
                email=user.email,
                display_name=user.display_name,
                role=Role(user.role),
            )
    except InvalidAccessToken:
        raise ApiError(
            401, "AUTHENTICATION_REQUIRED", "Authentication is required."
        ) from None
    except (ConfigurationError, SQLAlchemyError):
        raise ApiError(
            503, "DEPENDENCY_UNAVAILABLE", "The service is not ready."
        ) from None


def require_permission(permission: Permission):
    def check(
        user: Annotated[AuthenticatedUser, Depends(current_user)],
    ) -> AuthenticatedUser:
        principal = Principal(user_id=user.id, role=user.role, is_active=True)
        if not has_permission(principal, permission):
            raise ApiError(403, "FORBIDDEN", "This operation is not permitted.")
        return user

    return check
