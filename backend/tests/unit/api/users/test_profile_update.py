from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.api.users import profile
from app.schemas.users import UpdateUserRequest
from app.services.users.user import UserService


@pytest.mark.asyncio
async def test_put_me_only_forwards_fields_present_in_body() -> None:
    service = MagicMock(spec=UserService)
    service.update_profile = AsyncMock(return_value=SimpleNamespace())
    service.parse_user_profile = MagicMock(
        return_value={
            "id": "1", "email": "a@b.co", "name": None, "image": None,
            "created_at": "2024-01-01T00:00:00Z", "bio": "x", "phone": None,
            "location": None, "job_title": None, "company": None, "industry": None,
            "skills": [], "linkedin_url": None, "portfolio_url": None,
            "preferred_locations": [], "has_password": False,
        }
    )
    endpoint = profile.update_user_profile.__wrapped__

    await endpoint(
        request=MagicMock(),
        data=UpdateUserRequest(bio="x"),
        current_user=SimpleNamespace(),
        user_service=service,
    )

    sent = service.update_profile.await_args.args[1]
    assert sent == {"bio": "x"}
