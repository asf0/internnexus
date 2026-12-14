"""Helpers for signing in through the real /auth/oauth/callback route."""

from __future__ import annotations

from unittest.mock import patch
from uuid import uuid4

from app.auth.oauth import VerifiedOAuthUser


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
