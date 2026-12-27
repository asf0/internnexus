"""Unit tests for JWT module - token management."""

import pytest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch


from app.auth.jwt import create_access_token, decode_access_token


class TestAccessToken:
    """Test suite for JWT access token functions."""

    @pytest.fixture
    def mock_settings(self):
        """Mock settings for JWT."""
        with patch("app.auth.jwt.get_settings") as mock:
            mock_settings = Mock()
            mock_settings.auth_secret = "test-secret-key-32-characters-long"
            mock_settings.jwt_algorithm = "HS256"
            mock_settings.jwt_expiration_hours = 24
            mock.return_value = mock_settings
            yield mock

    def test_create_access_token(self, mock_settings):
        """Test creating a basic access token."""
        # Arrange
        data = {"sub": "user-123", "email": "test@example.com"}

        # Act
        token = create_access_token(data)

        # Assert
        assert token is not None
        assert isinstance(token, str)
        # Should be 3 parts separated by dots
        assert len(token.split(".")) == 3
        decoded = decode_access_token(token)
        assert decoded is not None
        assert {"iat", "jti", "exp"}.issubset(decoded)

    def test_create_access_token_with_expiration(self, mock_settings):
        """Test creating token with custom expiration."""
        data = {"sub": "user-123"}
        expires_delta = timedelta(hours=2)

        token = create_access_token(data, expires_delta=expires_delta)
        decoded = decode_access_token(token)

        assert decoded is not None
        assert decoded["sub"] == "user-123"
        assert decoded["exp"] - decoded["iat"] == int(expires_delta.total_seconds())

    def test_create_access_token_with_zero_expiration_delta(self, mock_settings):
        """Passing timedelta(0) must expire immediately rather than defaulting to 24h."""
        import jwt as pyjwt

        now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
        token = create_access_token(
            {"sub": "user-123"},
            expires_delta=timedelta(0),
            issued_at=now,
        )
        payload = pyjwt.decode(
            token,
            mock_settings.return_value.auth_secret,
            algorithms=["HS256"],
            options={"verify_exp": False},
        )
        assert payload["exp"] == payload["iat"]

    def test_create_access_token_uses_configured_default_expiration(self, mock_settings):
        mock_settings.return_value.jwt_expiration_hours = 2
        issued_at = datetime.now(timezone.utc).replace(microsecond=0)

        token = create_access_token({"sub": "user-123"}, issued_at=issued_at)
        decoded = decode_access_token(token)

        assert decoded is not None
        expiration = datetime.fromtimestamp(decoded["exp"], tz=timezone.utc)
        assert expiration == issued_at + timedelta(hours=2)
        assert decoded["exp"] - decoded["iat"] == 2 * 3600

    def test_create_access_token_includes_jti(self, mock_settings):
        """Test that token includes unique JWT ID."""
        # Arrange
        data = {"sub": "user-123"}

        # Act
        token1 = create_access_token(data)
        token2 = create_access_token(data)
        decoded1 = decode_access_token(token1)
        decoded2 = decode_access_token(token2)

        # Assert
        assert decoded1["jti"] != decoded2["jti"]

    def test_decode_access_token_valid(self, mock_settings):
        """Test decoding a valid token."""
        # Arrange
        data = {"sub": "user-123", "email": "test@example.com"}
        token = create_access_token(data)

        # Act
        decoded = decode_access_token(token)

        # Assert
        assert decoded is not None
        assert decoded["sub"] == "user-123"
        assert decoded["email"] == "test@example.com"

    def test_decode_access_token_invalid(self, mock_settings):
        """Test decoding an invalid token."""
        # Arrange
        invalid_token = "invalid.token.here"

        # Act
        decoded = decode_access_token(invalid_token)

        # Assert
        assert decoded is None

    def test_decode_access_token_expired(self, mock_settings):
        """Test decoding an expired token."""
        # Arrange
        data = {"sub": "user-123"}
        expired_delta = timedelta(seconds=-1)
        token = create_access_token(data, expires_delta=expired_delta)

        # Act
        decoded = decode_access_token(token)

        # Assert
        assert decoded is None

    def test_decode_access_token_wrong_secret(self, mock_settings):
        """Test decoding with wrong secret."""
        # Arrange
        data = {"sub": "user-123"}
        token = create_access_token(data)

        # Change settings to different secret
        mock_settings.return_value.auth_secret = "different-secret-that-is-at-least-32-chars"

        # Act
        decoded = decode_access_token(token)

        # Assert
        assert decoded is None


def test_tokens_are_never_signed_or_verified_with_an_empty_secret() -> None:
    from types import SimpleNamespace

    import pytest

    from app.auth import jwt as jwt_module

    settings = SimpleNamespace(auth_secret="", jwt_algorithm="HS256", jwt_expiration_hours=1)
    with patch.object(jwt_module, "get_settings", return_value=settings):
        with pytest.raises(RuntimeError, match="AUTH_SECRET"):
            jwt_module.create_access_token(data={"sub": "u"}, jti="j")
        with pytest.raises(RuntimeError, match="AUTH_SECRET"):
            jwt_module.decode_access_token("x.y.z")
