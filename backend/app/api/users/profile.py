"""Profile read/update and account deletion."""

from __future__ import annotations

from typing import Annotated, Any, cast

from fastapi import APIRouter, Body, Depends, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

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


async def _profile_update(
    body: Annotated[dict[str, Any], Body()],
    current_user: Annotated[User, Depends(current_user_dependency)],
) -> UpdateUserRequest:
    """Validate the update, leaving out length-limited values that did not change.

    The settings form sends every field back on each save, so a phone or URL
    stored before those limits existed would otherwise block saving anything.
    """
    for field in ("phone", "linkedin_url", "portfolio_url"):
        if body.get(field) is not None and body[field] == getattr(current_user, field):
            del body[field]
    try:
        return UpdateUserRequest.model_validate(body)
    except ValidationError as exc:
        errors = [{**error, "loc": ("body", *error["loc"])} for error in exc.errors(include_url=False)]
        raise RequestValidationError(errors, body=body) from exc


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
    data: Annotated[UpdateUserRequest, Depends(_profile_update)],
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
