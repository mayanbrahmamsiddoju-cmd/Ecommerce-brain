from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.core.exceptions import ApiError
from app.core.permissions import Permission, Role
from app.core.security import hash_password
from app.database.models.audit_event import AuditEvent
from app.database.models.refresh_token import RefreshToken
from app.database.models.user import User
from app.database.session import get_session
from app.dependencies import AuthenticatedUser, require_permission

router = APIRouter(prefix="/api/v1/users", tags=["users"])
Admin = Annotated[
    AuthenticatedUser, Depends(require_permission(Permission.MANAGE_USERS))
]


class CreateUser(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=12, max_length=72, repr=False)
    display_name: str = Field(min_length=1, max_length=120)
    role: Role

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        value = value.strip().lower()
        if value.count("@") != 1 or any(c.isspace() for c in value):
            raise ValueError("Invalid email")
        local, domain = value.split("@")
        if not local or not domain:
            raise ValueError("Invalid email")
        return value

    @field_validator("password")
    @classmethod
    def password_bytes(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 72:
            raise ValueError("Password exceeds bcrypt's 72-byte limit")
        return value


class UpdateUser(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    role: Role | None = None
    is_active: bool | None = None


class UserView(BaseModel):
    id: UUID
    email: str
    display_name: str
    role: Role
    is_active: bool

    model_config = {"from_attributes": True}


def _check_admin(session, admin: AuthenticatedUser) -> None:
    user = session.scalar(select(User).where(User.id == admin.id).with_for_update())
    if user is None or not user.is_active or user.role != Role.ADMIN:
        raise ApiError(403, "FORBIDDEN", "This operation is not permitted.")


@router.post("", response_model=UserView, status_code=201)
def create_user(body: CreateUser, request: Request, admin: Admin) -> UserView:
    try:
        with get_session() as session:
            _check_admin(session, admin)
            user = User(
                email=body.email,
                password_hash=hash_password(body.password),
                display_name=body.display_name.strip(),
                role=body.role.value,
            )
            if not user.display_name:
                raise ApiError(422, "VALIDATION_ERROR", "Display name is required.")
            session.add(user)
            session.flush()
            session.add(
                AuditEvent(
                    actor_id=admin.id,
                    action="USER_CREATED",
                    resource_type="USER",
                    resource_id=user.id,
                    request_id=request.state.request_id,
                    after_data={"role": user.role, "is_active": user.is_active},
                )
            )
            result = UserView.model_validate(user)
            session.commit()
            return result
    except IntegrityError:
        raise ApiError(409, "CONFLICT", "User could not be created.") from None
    except SQLAlchemyError:
        raise ApiError(
            503, "DEPENDENCY_UNAVAILABLE", "The service is not ready."
        ) from None


@router.get("")
def list_users(
    admin: Admin,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict:
    try:
        with get_session() as session:
            _check_admin(session, admin)
            users = session.scalars(
                select(User)
                .order_by(User.created_at, User.id)
                .offset(offset)
                .limit(limit + 1)
            ).all()
            return {
                "items": [UserView.model_validate(u) for u in users[:limit]],
                "next_offset": offset + limit if len(users) > limit else None,
            }
    except SQLAlchemyError:
        raise ApiError(
            503, "DEPENDENCY_UNAVAILABLE", "The service is not ready."
        ) from None


@router.get("/{user_id}", response_model=UserView)
def get_user(user_id: UUID, admin: Admin) -> UserView:
    try:
        with get_session() as session:
            _check_admin(session, admin)
            user = session.get(User, user_id)
            if user is None:
                raise ApiError(404, "RESOURCE_NOT_FOUND", "User not found.")
            return UserView.model_validate(user)
    except SQLAlchemyError:
        raise ApiError(
            503, "DEPENDENCY_UNAVAILABLE", "The service is not ready."
        ) from None


@router.patch("/{user_id}", response_model=UserView)
def update_user(
    user_id: UUID, body: UpdateUser, request: Request, admin: Admin
) -> UserView:
    try:
        with get_session() as session:
            _check_admin(session, admin)
            user = session.scalar(
                select(User).where(User.id == user_id).with_for_update()
            )
            if user is None:
                raise ApiError(404, "RESOURCE_NOT_FOUND", "User not found.")
            if user.id == admin.id and (
                body.is_active is False
                or (body.role is not None and body.role != Role.ADMIN)
            ):
                raise ApiError(
                    409,
                    "CONFLICT",
                    "Administrators cannot deactivate or demote themselves.",
                )
            before = {
                "role": user.role,
                "is_active": user.is_active,
                "display_name": user.display_name,
            }
            if body.display_name is not None:
                user.display_name = body.display_name.strip()
                if not user.display_name:
                    raise ApiError(422, "VALIDATION_ERROR", "Display name is required.")
            if body.role is not None:
                user.role = body.role.value
            if body.is_active is not None:
                user.is_active = body.is_active
                if not body.is_active:
                    session.execute(
                        update(RefreshToken)
                        .where(
                            RefreshToken.user_id == user.id,
                            RefreshToken.revoked_at.is_(None),
                        )
                        .values(revoked_at=datetime.now(UTC))
                    )
            after = {
                "role": user.role,
                "is_active": user.is_active,
                "display_name": user.display_name,
            }
            session.add(
                AuditEvent(
                    actor_id=admin.id,
                    action="USER_UPDATED",
                    resource_type="USER",
                    resource_id=user.id,
                    request_id=request.state.request_id,
                    before_data=before,
                    after_data=after,
                )
            )
            session.flush()
            result = UserView.model_validate(user)
            session.commit()
            return result
    except SQLAlchemyError:
        raise ApiError(
            503, "DEPENDENCY_UNAVAILABLE", "The service is not ready."
        ) from None
