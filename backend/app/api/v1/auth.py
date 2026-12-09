import hashlib
import hmac
import re
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError

from app.auth import service
from app.auth.refresh_sessions import RefreshStatus
from app.config import ConfigurationError
from app.core.exceptions import ApiError
from app.core.permissions import Role
from app.core.security import access_token_settings
from app.database.models.audit_event import AuditEvent
from app.database.session import get_session
from app.dependencies import AuthenticatedUser, current_user

router = APIRouter(prefix="/api/v1/auth", tags=["authentication"])
_COOKIE = "refresh_token"


class UserProfile(BaseModel):
    id: UUID
    email: str
    display_name: str
    role: Role


class LoginRequest(BaseModel):
    email: str = Field(min_length=1, max_length=320)
    password: str = Field(min_length=1, max_length=72, repr=False)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    csrf_token: str


def _csrf(token: str) -> str:
    return hashlib.sha256(("csrf:" + token).encode("utf-8")).hexdigest()


def _check_csrf(request: Request) -> str:
    token = request.cookies.get(_COOKIE, "")
    header = request.headers.get("X-CSRF-Token", "")
    if (
        not re.fullmatch(r"[A-Za-z0-9_-]{43}", token)
        or not re.fullmatch(r"[0-9a-f]{64}", header)
        or not hmac.compare_digest(_csrf(token), header)
    ):
        raise ApiError(403, "FORBIDDEN", "CSRF validation failed.")
    return token


def _set_tokens(
    response: Response, tokens: service.AuthenticationTokens
) -> TokenResponse:
    token = tokens.refresh_token.token
    response.set_cookie(
        _COOKIE,
        token,
        max_age=7 * 86400,
        httponly=True,
        secure=True,
        samesite="strict",
        path="/api/v1/auth",
    )
    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(
        "csrf_token",
        _csrf(token),
        max_age=7 * 86400,
        secure=True,
        samesite="strict",
        path="/",
    )
    return TokenResponse(access_token=tokens.access_token, csrf_token=_csrf(token))


def _audit(
    session, request: Request, action: str, actor_id: UUID | None = None
) -> None:
    session.add(
        AuditEvent(
            actor_id=actor_id,
            action=action,
            resource_type="AUTH",
            resource_id=actor_id,
            request_id=request.state.request_id,
        )
    )


@router.post("/login", response_model=TokenResponse)
def login(body: LoginRequest, request: Request, response: Response) -> TokenResponse:
    try:
        settings = access_token_settings()
        with get_session() as session:
            tokens = service.authenticate(session, body.email, body.password, settings)
            _audit(
                session,
                request,
                "LOGIN_SUCCESS" if tokens else "LOGIN_FAILED",
                tokens.user_id if tokens else None,
            )
            session.commit()
    except (ConfigurationError, SQLAlchemyError):
        raise ApiError(
            503, "DEPENDENCY_UNAVAILABLE", "The service is not ready."
        ) from None
    if tokens is None:
        raise ApiError(401, "INVALID_CREDENTIALS", "Invalid credentials.")
    return _set_tokens(response, tokens)


@router.post("/refresh", response_model=TokenResponse)
def refresh(request: Request, response: Response) -> TokenResponse:
    token = _check_csrf(request)
    try:
        settings = access_token_settings()
        with get_session() as session:
            result = service.refresh_authentication(session, token, settings)
            _audit(
                session,
                request,
                "REFRESH_" + result.status.value,
                result.tokens.user_id if result.tokens else None,
            )
            session.commit()
    except (ConfigurationError, SQLAlchemyError):
        raise ApiError(
            503, "DEPENDENCY_UNAVAILABLE", "The service is not ready."
        ) from None
    if result.status != RefreshStatus.OK or result.tokens is None:
        raise ApiError(401, "TOKEN_REVOKED", "Refresh session is invalid.")
    return _set_tokens(response, result.tokens)


@router.post("/logout", status_code=204)
def logout(
    request: Request,
    response: Response,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> None:
    token = _check_csrf(request)
    try:
        with get_session() as session:
            service.logout(session, token, user.id)
            _audit(session, request, "LOGOUT", user.id)
            session.commit()
    except SQLAlchemyError:
        raise ApiError(
            503, "DEPENDENCY_UNAVAILABLE", "The service is not ready."
        ) from None
    response.delete_cookie(
        _COOKIE, path="/api/v1/auth", secure=True, httponly=True, samesite="strict"
    )
    response.delete_cookie("csrf_token", path="/", secure=True, samesite="strict")
    response.headers["Cache-Control"] = "no-store"


@router.get("/me", response_model=UserProfile)
def me(
    response: Response, user: Annotated[AuthenticatedUser, Depends(current_user)]
) -> UserProfile:
    response.headers["Cache-Control"] = "no-store"
    return UserProfile(
        id=user.id, email=user.email, display_name=user.display_name, role=user.role
    )
