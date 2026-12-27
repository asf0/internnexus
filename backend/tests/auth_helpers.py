"""Helpers for signing in through the real /auth/oauth/callback route."""

from __future__ import annotations

from dataclasses import dataclass
from unittest.mock import patch
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.oauth import VerifiedOAuthUser
from app.models import Admin, AdminRole


@dataclass(frozen=True)
class SignedInUser:
    """Result of signing in via /auth/oauth/callback."""

    headers: dict[str, str]
    token: str
    user_id: UUID
    email: str


async def oauth_sign_in(
    client,
    email: str,
    *,
    provider: str = "github",
    provider_account_id: str | None = None,
    name: str | None = "Test User",
):
    """POST /auth/oauth/callback with the provider verification patched out."""
    verified = VerifiedOAuthUser(
        provider=provider,
        provider_account_id=provider_account_id or uuid4().hex,
        email=email,
        name=name,
    )

    async def _verify(_provider: str, _token: str) -> VerifiedOAuthUser:
        return verified

    with patch("app.api.auth.verify_oauth_token", _verify):
        return await client.post(
            "/auth/oauth/callback", json={"provider": provider, "access_token": "t"}
        )


async def sign_in_user(
    client,
    db_session: AsyncSession | None = None,
    *,
    role: AdminRole | None = None,
    email_prefix: str = "user",
    email: str | None = None,
    name: str | None = "Test User",
    provider: str = "github",
) -> SignedInUser:
    """Sign in via /auth/oauth/callback and optionally grant an Admin role."""
    resolved_email = email or f"{email_prefix}_{uuid4().hex[:8]}@example.com"
    response = await oauth_sign_in(client, resolved_email, provider=provider, name=name)
    assert response.status_code == 200, response.text
    payload = response.json()
    token = payload["access_token"]
    user_id = UUID(payload["user"]["id"])
    if role is not None:
        if db_session is None:
            raise ValueError("db_session is required when granting an admin role")
        db_session.add(Admin(id=uuid4(), user_id=user_id, role=role))
        await db_session.commit()
    return SignedInUser(
        headers={"Authorization": f"Bearer {token}"},
        token=token,
        user_id=user_id,
        email=resolved_email,
    )
