"""Unit tests for auth service."""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from fastapi import HTTPException

from app.services.users.auth_service import AuthService
from app.services.errors import AuthErrorMessages, ConflictError
from app.models import User


class TestAuthService:
    """Test suite for AuthService."""

    @pytest.fixture
    def mock_session(self):
        """Create a mock async session."""
        session = AsyncMock()
        session.add = MagicMock()
        session.commit = AsyncMock()
        session.flush = AsyncMock()
        return session

    @pytest.fixture
    def mock_user_repo(self):
        """Create a mock user repository."""
        repo = AsyncMock()
        return repo

    @pytest.fixture
    def mock_account_repo(self):
        """Create a mock account repository."""
        repo = AsyncMock()
        return repo

    @pytest.fixture
    def mock_password_repo(self):
        """Create a mock password history repository."""
        repo = AsyncMock()
        return repo

    @pytest.fixture
    def auth_service(self, mock_session, mock_user_repo, mock_account_repo, mock_password_repo):
        """Create an AuthService with mocked dependencies."""
        service = AuthService(mock_session)
        service.user_repo = mock_user_repo
        service.account_repo = mock_account_repo
        service.password_repo = mock_password_repo
        return service

    @pytest.mark.asyncio
    async def test_register_user_success(self, auth_service, mock_user_repo, mock_account_repo):
        """Test successful user registration."""
        # Arrange
        mock_user_repo.get_by_email.return_value = None
        mock_user = MagicMock(spec=User)
        mock_user.id = uuid4()
        mock_user.email = "test@example.com"
        mock_user.name = "Test User"
        mock_user.password_changed_at = None
        mock_user_repo.create_user.return_value = mock_user
        mock_account_repo.create_credentials_account = AsyncMock()

        # Act
        with patch("app.services.users.auth_service.create_access_token") as mock_create_token:
            mock_create_token.return_value = "test-token"
            user, token = await auth_service.register_user(
                email="test@example.com", password="SecurePass123!", name="Test User"
            )

        # Assert
        assert user == mock_user
        assert token == "test-token"
        mock_user_repo.create_user.assert_called_once()
        mock_account_repo.create_credentials_account.assert_called_once()
        auth_service.session.commit.assert_called_once()

    @pytest.mark.asyncio
    async def test_register_user_email_exists_with_oauth(
        self, auth_service, mock_user_repo, mock_account_repo
    ):
        """Test registration when email exists with OAuth provider."""
        # Arrange
        existing_user = MagicMock(spec=User)
        existing_user.id = uuid4()
        mock_user_repo.get_by_email.return_value = existing_user
        mock_account_repo.get_oauth_providers.return_value = ["google"]

        # Act & Assert
        with pytest.raises(ConflictError) as exc_info:
            await auth_service.register_user(
                email="test@example.com", password="SecurePass123!", name="Test User"
            )

        assert exc_info.value.action is None
        assert "google" not in exc_info.value.message.lower()
        assert exc_info.value.message == AuthErrorMessages.REGISTRATION_FAILED

    @pytest.mark.asyncio
    async def test_register_user_email_exists_without_oauth(
        self, auth_service, mock_user_repo, mock_account_repo
    ):
        """Test registration when email exists without OAuth."""
        # Arrange
        existing_user = MagicMock(spec=User)
        existing_user.id = uuid4()
        mock_user_repo.get_by_email.return_value = existing_user
        mock_account_repo.get_oauth_providers.return_value = []

        # Act & Assert
        with pytest.raises(ConflictError) as exc_info:
            await auth_service.register_user(
                email="test@example.com", password="SecurePass123!", name="Test User"
            )

        assert exc_info.value.action is None
        assert exc_info.value.message == AuthErrorMessages.REGISTRATION_FAILED

    @pytest.mark.asyncio
    async def test_login_user_success(self, auth_service, mock_user_repo):
        """Test successful user login."""
        # Arrange
        mock_user = MagicMock(spec=User)
        mock_user.id = uuid4()
        mock_user.email = "test@example.com"
        mock_user.name = "Test User"
        mock_user.hashed_password = "$argon2id$v=19$m=65536,t=3,p=4$..."
        mock_user.password_changed_at = None
        mock_user_repo.get_by_email.return_value = mock_user

        # Act
        with (
            patch("app.services.users.auth_service.verify_password") as mock_verify,
            patch("app.services.users.auth_service.create_access_token") as mock_create_token,
        ):
            mock_verify.return_value = True
            mock_create_token.return_value = "test-token"
            user, token = await auth_service.login_user(
                email="test@example.com", password="SecurePass123!"
            )

        # Assert
        assert user == mock_user
        assert token == "test-token"

    @pytest.mark.asyncio
    async def test_login_user_not_found(self, auth_service, mock_user_repo):
        """Test login with non-existent email."""
        # Arrange
        mock_user_repo.get_by_email.return_value = None

        # Act & Assert
        with pytest.raises(HTTPException) as exc_info:
            await auth_service.login_user(email="test@example.com", password="SecurePass123!")

        assert exc_info.value.status_code == 401

    @pytest.mark.asyncio
    async def test_login_user_wrong_password(self, auth_service, mock_user_repo):
        """Test login with incorrect password."""
        # Arrange
        mock_user = MagicMock(spec=User)
        mock_user.hashed_password = "$argon2id$..."
        mock_user_repo.get_by_email.return_value = mock_user

        # Act & Assert
        with patch("app.services.users.auth_service.verify_password") as mock_verify:
            mock_verify.return_value = False
            with pytest.raises(HTTPException) as exc_info:
                await auth_service.login_user(email="test@example.com", password="WrongPass123!")

        assert exc_info.value.status_code == 401

    @pytest.mark.asyncio
    async def test_login_user_oauth_account_no_password(
        self, auth_service, mock_user_repo, mock_account_repo
    ):
        """Test login for OAuth user without password."""
        # Arrange
        mock_user = MagicMock(spec=User)
        mock_user.hashed_password = None
        mock_user_repo.get_by_email.return_value = mock_user
        mock_account_repo.get_oauth_providers.return_value = ["github"]

        # Act & Assert
        with pytest.raises(HTTPException) as exc_info:
            await auth_service.login_user(email="test@example.com", password="anypassword")

        assert exc_info.value.status_code == 401
        assert exc_info.value.detail["message"] == AuthErrorMessages.INVALID_CREDENTIALS
        assert "action" not in exc_info.value.detail
        assert "providers" not in exc_info.value.detail

    @pytest.mark.asyncio
    @pytest.mark.parametrize("user_kind", ["unknown", "oauth_only"])
    async def test_login_runs_dummy_verify_without_password(
        self, auth_service, mock_user_repo, user_kind
    ):
        if user_kind == "unknown":
            mock_user_repo.get_by_email.return_value = None
        else:
            mock_user = MagicMock(spec=User)
            mock_user.hashed_password = None
            mock_user_repo.get_by_email.return_value = mock_user

        with patch("app.services.users.auth_service.verify_password") as mock_verify:
            mock_verify.return_value = True  # even a "match" must not log in
            with pytest.raises(HTTPException) as exc_info:
                await auth_service.login_user(email="x@example.com", password="whatever")

        mock_verify.assert_called_once()
        assert exc_info.value.detail["message"] == AuthErrorMessages.INVALID_CREDENTIALS

    @pytest.mark.asyncio
    async def test_oauth_claims_unverified_password_account(
        self, auth_service, mock_user_repo, mock_account_repo
    ):
        user = MagicMock(spec=User)
        user.id = uuid4()
        user.email = "victim@example.com"
        user.email_verified = False
        user.hashed_password = "attacker-chosen-hash"
        user.password_changed_at = None
        user.name = None
        user.image = None
        mock_user_repo.get_by_email.return_value = user
        mock_account_repo.get_by_provider.return_value = None
        auth_service.revoke_all_sessions = AsyncMock()

        with patch("app.services.users.auth_service.create_access_token", return_value="tok"):
            result, token = await auth_service.handle_oauth_callback(
                provider="google", provider_account_id="sub1", email="victim@example.com"
            )

        assert user.hashed_password is None
        assert user.email_verified is True
        assert user.password_changed_at is not None
        auth_service.revoke_all_sessions.assert_awaited_once_with(user.id)
        deleted = {c.args[0].table.name for c in auth_service.session.execute.await_args_list}
        assert "mcp_api_keys" in deleted
        mock_account_repo.create_oauth_account.assert_awaited_once()
        assert token == "tok"

    @pytest.mark.asyncio
    async def test_oauth_keeps_password_of_verified_account(
        self, auth_service, mock_user_repo, mock_account_repo
    ):
        user = MagicMock(spec=User)
        user.id = uuid4()
        user.email = "ok@example.com"
        user.email_verified = True
        user.hashed_password = "real-hash"
        user.name = "N"
        user.image = "i"
        mock_user_repo.get_by_email.return_value = user
        mock_account_repo.get_by_provider.return_value = MagicMock()
        auth_service.revoke_all_sessions = AsyncMock()

        with patch("app.services.users.auth_service.create_access_token", return_value="tok"):
            await auth_service.handle_oauth_callback(
                provider="google", provider_account_id="sub1", email="ok@example.com"
            )

        assert user.hashed_password == "real-hash"
        auth_service.revoke_all_sessions.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_set_password_success(self, auth_service, mock_account_repo):
        """Test setting password for OAuth user."""
        # Arrange
        mock_user = MagicMock(spec=User)
        mock_user.id = uuid4()
        mock_user.email = "test@example.com"
        mock_user.hashed_password = None
        mock_user.password_changed_at = None

        # Act
        with (
            patch("app.services.users.auth_service.get_password_hash") as mock_hash,
            patch("app.services.users.auth_service.create_access_token") as mock_create_token,
        ):
            mock_hash.return_value = "hashed-password"
            mock_create_token.return_value = "test-token"
            user, token = await auth_service.set_password(mock_user, "NewPass123!")

        # Assert
        assert user.hashed_password == "hashed-password"
        assert token == "test-token"
        assert mock_user.password_changed_at is not None
        auth_service.session.commit.assert_called_once()

    @pytest.mark.asyncio
    async def test_set_password_rejects_overwriting_existing_password(self, auth_service):
        mock_user = MagicMock(spec=User)
        mock_user.hashed_password = "existing-hash"

        with pytest.raises(HTTPException) as exc_info:
            await auth_service.set_password(mock_user, "NewPass123!")

        assert exc_info.value.status_code == 409
        assert exc_info.value.detail["action"] == "CHANGE_PASSWORD"
        auth_service.session.commit.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_change_password_success(self, auth_service, mock_password_repo):
        """Test changing password with correct current password."""
        # Arrange
        mock_user = MagicMock(spec=User)
        mock_user.id = uuid4()
        mock_user.hashed_password = "old-hashed-password"

        # Act
        with (
            patch("app.services.users.auth_service.verify_password") as mock_verify,
            patch("app.services.users.auth_service.get_password_hash") as mock_hash,
        ):
            mock_verify.return_value = True
            mock_hash.return_value = "new-hashed-password"
            await auth_service.change_password(
                user=mock_user, current_password="OldPass123!", new_password="NewPass123!"
            )

        # Assert
        assert mock_user.hashed_password == "new-hashed-password"
        auth_service.session.commit.assert_called_once()

    @pytest.mark.asyncio
    async def test_change_password_wrong_current(self, auth_service):
        """Test changing password with incorrect current password."""
        # Arrange
        mock_user = MagicMock(spec=User)
        mock_user.hashed_password = "old-hashed-password"

        # Act & Assert
        with patch("app.services.users.auth_service.verify_password") as mock_verify:
            mock_verify.return_value = False
            with pytest.raises(HTTPException) as exc_info:
                await auth_service.change_password(
                    user=mock_user, current_password="WrongPass123!", new_password="NewPass123!"
                )

        assert exc_info.value.status_code == 401

    @pytest.mark.asyncio
    async def test_change_password_same_as_old(self, auth_service):
        """Test changing password to same as current."""
        # Arrange
        mock_user = MagicMock(spec=User)
        mock_user.hashed_password = "hashed-password"

        # Act & Assert
        with patch("app.services.users.auth_service.verify_password") as mock_verify:
            mock_verify.return_value = True
            with pytest.raises(HTTPException) as exc_info:
                await auth_service.change_password(
                    user=mock_user,
                    current_password="CurrentPass123!",
                    new_password="CurrentPass123!",
                )

        assert exc_info.value.status_code == 400
        assert "same as the current" in exc_info.value.detail["message"]

    @pytest.mark.asyncio
    async def test_logout_revokes_current_authoritative_session(self, auth_service):
        authoritative_session = MagicMock()

        await auth_service.logout(authoritative_session)

        auth_service.session.delete.assert_awaited_once_with(authoritative_session)
        auth_service.session.commit.assert_awaited()
