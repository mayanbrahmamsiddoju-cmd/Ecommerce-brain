from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel

from app.core.permissions import Role
from app.dependencies import AuthenticatedUser, current_user

router = APIRouter(prefix="/api/v1/auth", tags=["authentication"])


class UserProfile(BaseModel):
    id: UUID
    email: str
    display_name: str
    role: Role


@router.get("/me", response_model=UserProfile)
def me(
    response: Response, user: Annotated[AuthenticatedUser, Depends(current_user)]
) -> UserProfile:
    response.headers["Cache-Control"] = "no-store"
    return UserProfile(
        id=user.id, email=user.email, display_name=user.display_name, role=user.role
    )
