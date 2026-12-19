"""Profile read/update and account deletion."""

from __future__ import annotations

from typing import Annotated, cast

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.api.users.dependencies import (
    current_user_dependency,
    user_service_dependency,
)
from app.models import User
from app.infra.rate_limiter import RATE_LIMITS, limiter
from app.schemas.users import UpdateUserRequest, UserProfileResponse
from app.services.users.admin_roles import LastSuperAdminError
from app.services.users.user import UpdateProfileData, UserService

router = APIRouter()


@router.get("/me", response_model=UserProfileResponse)
@limiter.limit(RATE_LIMITS["user_me"])
def get_current_user_profile(
    request: Request,
    current_user: Annotated[User, Depends(current_user_dependency)],
    user_service: UserService = Depends(user_service_dependency),
) -> UserProfileResponse:
    return UserProfileResponse(**user_service.parse_user_profile(current_user))


@router.put("/me", response_model=UserProfileResponse)
@limiter.limit(RATE_LIMITS["user_update"])
async def update_user_profile(
    request: Request,
    data: UpdateUserRequest,
    current_user: Annotated[User, Depends(current_user_dependency)],
    user_service: UserService = Depends(user_service_dependency),
) -> UserProfileResponse:
    profile_update = cast(UpdateProfileData, data.model_dump(exclude_unset=True))
    user = await user_service.update_profile(current_user, profile_update)
    return UserProfileResponse(**user_service.parse_user_profile(user))


@router.delete("/me")
@limiter.limit(RATE_LIMITS["user_delete"])
async def delete_account(
    request: Request,
    current_user: Annotated[User, Depends(current_user_dependency)],
    user_service: UserService = Depends(user_service_dependency),
) -> dict:
    try:
        await user_service.delete_account(current_user)
    except LastSuperAdminError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You are the only super admin. Grant the role to another account before deleting this one.",
        ) from exc
    return {"message": "Account deleted successfully"}
