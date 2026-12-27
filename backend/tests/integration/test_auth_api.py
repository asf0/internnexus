"""Integration tests for auth API endpoints (OAuth-only)."""

from unittest.mock import AsyncMock, patch

import pytest

from app.auth.oauth import OAuthVerificationError

pytestmark = pytest.mark.integration


class TestAuthAPI:
    """Test suite for authentication API endpoints."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("path", ["/auth/register", "/auth/login", "/auth/set-password"])
    async def test_password_routes_are_gone(self, client, path):
        response = await client.post(path, json={})
        assert response.status_code in (404, 405)

    @pytest.mark.asyncio
    async def test_oauth_callback_invalid_provider(self, client):
        """Test OAuth callback with invalid provider."""
        oauth_data = {"provider": "invalid-provider", "access_token": "token"}

        response = await client.post("/auth/oauth/callback", json=oauth_data)

        assert response.status_code == 422  # Validation error

    @pytest.mark.asyncio
    async def test_oauth_callback_verification_failed(self, client):
        """Test OAuth callback when token verification fails."""
        oauth_data = {"provider": "google", "access_token": "invalid-token"}

        with patch(
            "app.api.auth.verify_oauth_token",
            new=AsyncMock(side_effect=OAuthVerificationError("google", "Invalid or expired token")),
        ):
            response = await client.post("/auth/oauth/callback", json=oauth_data)

        assert response.status_code == 401
        assert "OAUTH_VERIFICATION_FAILED" in str(response.json())
