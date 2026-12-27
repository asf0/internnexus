"""Unit tests for auth service."""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from app.services.users.auth_service import AuthService
from app.models import User


class TestAuthService:
    """Test suite for AuthService."""

    @pytest.fixture
    def mock_session(self):
        session = AsyncMock()
        session.add = MagicMock()
        session.commit = AsyncMock()
        session.flush = AsyncMock()
        session.begin_nested = MagicMock(return_value=AsyncMock())
        return session

    @pytest.fixture
    def mock_user_repo(self):
        repo = AsyncMock()
        repo.get_by_email_ci.return_value = None
        return repo

    @pytest.fixture
    def mock_account_repo(self):
        repo = AsyncMock()
        repo.get_by_provider_account_id.return_value = None
        repo.get_oauth_providers.return_value = []
        repo.get_by_provider.return_value = None
        return repo

    @pytest.fixture
    def auth_service(self, mock_session, mock_user_repo, mock_account_repo):
        service = AuthService(mock_session)
        service.user_repo = mock_user_repo
        service.account_repo = mock_account_repo
        return service

    @staticmethod
    def _user(**overrides):
        user = MagicMock(spec=User)
        user.id = uuid4()
        user.is_deleted = False
        user.email = "ok@example.com"
        user.email_verified = True
        user.hashed_password = None
        user.name = "N"
        user.image = "i"
        for key, value in overrides.items():
            setattr(user, key, value)
        return user

    @pytest.mark.asyncio
    async def test_oauth_claims_unverified_password_account(
        self, auth_service, mock_user_repo, mock_account_repo
    ):
        user = self._user(
            email="victim@example.com",
            email_verified=False,
            hashed_password="attacker-chosen-hash",
            name=None,
            image=None,
        )
        mock_user_repo.get_by_email_ci.return_value = user
        mock_account_repo.get_by_provider.return_value = None
        auth_service.revoke_all_sessions = AsyncMock()

        with patch("app.services.users.auth_service.create_access_token", return_value="tok"):
            _, token = await auth_service.handle_oauth_callback(
                provider="google", provider_account_id="sub1", email="Victim@example.com"
            )

        assert user.hashed_password is None
        assert user.email_verified is True
        auth_service.revoke_all_sessions.assert_awaited_once_with(user.id)
        deleted = {c.args[0].table.name for c in auth_service.session.execute.await_args_list}
        assert "mcp_api_keys" in deleted
        mock_account_repo.create_oauth_account.assert_awaited_once()
        assert token == "tok"

    @pytest.mark.asyncio
    async def test_oauth_known_account_signs_in_without_email_lookup_or_claim(
        self, auth_service, mock_user_repo, mock_account_repo
    ):
        user = self._user(email="old@example.com")
        mock_account_repo.get_by_provider_account_id.return_value = MagicMock(user_id=user.id)
        mock_user_repo.get_by_id.return_value = user
        auth_service.revoke_all_sessions = AsyncMock()

        with patch("app.services.users.auth_service.create_access_token", return_value="tok"):
            result, _ = await auth_service.handle_oauth_callback(
                provider="github", provider_account_id="gh1", email="new@example.com"
            )

        assert result is user
        assert user.email == "new@example.com"
        mock_user_repo.create_user.assert_not_awaited()
        mock_account_repo.create_oauth_account.assert_not_awaited()
        auth_service.revoke_all_sessions.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_oauth_known_account_keeps_email_when_new_one_is_taken(
        self, auth_service, mock_user_repo, mock_account_repo
    ):
        user = self._user(email="old@example.com")
        mock_account_repo.get_by_provider_account_id.return_value = MagicMock(user_id=user.id)
        mock_user_repo.get_by_id.return_value = user
        mock_user_repo.get_by_email_ci.return_value = self._user(email="new@example.com")

        with patch("app.services.users.auth_service.create_access_token", return_value="tok"):
            await auth_service.handle_oauth_callback(
                provider="github", provider_account_id="gh1", email="new@example.com"
            )

        assert user.email == "old@example.com"

    @pytest.mark.asyncio
    async def test_oauth_keeps_password_of_verified_account(
        self, auth_service, mock_user_repo, mock_account_repo
    ):
        user = self._user(hashed_password="real-hash")
        mock_user_repo.get_by_email_ci.return_value = user
        mock_account_repo.get_by_provider.return_value = MagicMock()
        auth_service.revoke_all_sessions = AsyncMock()

        with patch("app.services.users.auth_service.create_access_token", return_value="tok"):
            await auth_service.handle_oauth_callback(
                provider="google", provider_account_id="sub1", email="ok@example.com"
            )

        assert user.hashed_password == "real-hash"
        auth_service.revoke_all_sessions.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_logout_revokes_current_authoritative_session(self, auth_service):
        authoritative_session = MagicMock()

        await auth_service.logout(authoritative_session)

        auth_service.session.delete.assert_awaited_once_with(authoritative_session)
        auth_service.session.commit.assert_awaited()

    @pytest.mark.asyncio
    async def test_oauth_does_not_link_to_an_account_owned_by_another_provider(
        self, auth_service, mock_session, mock_user_repo, mock_account_repo
    ):
        """A matching email alone used to link the new provider and sign the caller in."""
        from fastapi import HTTPException

        victim = self._user(email="a@corp.com")
        mock_user_repo.get_by_email_ci.return_value = victim
        mock_account_repo.get_oauth_providers.return_value = ["Github"]

        with pytest.raises(HTTPException) as exc_info:
            await auth_service.handle_oauth_callback(
                provider="google", provider_account_id="attacker-sub", email="A@corp.com"
            )

        assert exc_info.value.status_code == 409
        assert exc_info.value.detail["code"] == "account_exists_other_provider"
        mock_account_repo.create_oauth_account.assert_not_awaited()
        mock_session.add.assert_not_called()  # no session issued
        mock_session.commit.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_oauth_still_links_a_verified_account_that_has_no_provider(
        self, auth_service, mock_user_repo, mock_account_repo
    ):
        user = self._user()
        mock_user_repo.get_by_email_ci.return_value = user
        mock_account_repo.get_oauth_providers.return_value = []
        mock_account_repo.get_by_provider.return_value = None

        with patch("app.services.users.auth_service.create_access_token", return_value="tok"):
            _, token = await auth_service.handle_oauth_callback(
                provider="google", provider_account_id="sub1", email="ok@example.com"
            )

        assert token == "tok"
        mock_account_repo.create_oauth_account.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_oauth_rejects_a_deactivated_user(
        self, auth_service, mock_session, mock_user_repo, mock_account_repo
    ):
        from fastapi import HTTPException

        user = self._user(is_deleted=True)
        mock_account_repo.get_by_provider_account_id.return_value = MagicMock(user_id=user.id)
        mock_user_repo.get_by_id.return_value = user

        with pytest.raises(HTTPException) as exc_info:
            await auth_service.handle_oauth_callback(
                provider="google", provider_account_id="sub1", email="ok@example.com"
            )

        assert exc_info.value.status_code == 403
        assert exc_info.value.detail["code"] == "account_deactivated"
        mock_session.add.assert_not_called()
        mock_session.commit.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_oauth_integrity_error_rejects_when_provider_not_linked_to_user(
        self, auth_service, mock_session, mock_user_repo, mock_account_repo
    ):
        from fastapi import HTTPException
        from sqlalchemy.exc import IntegrityError

        victim = self._user(email="victim@example.com")
        mock_user_repo.get_by_email_ci.return_value = victim
        mock_account_repo.get_oauth_providers.return_value = []
        mock_account_repo.get_by_provider.return_value = None
        mock_account_repo.create_oauth_account.side_effect = IntegrityError("stmt", {}, Exception("dup"))

        with pytest.raises(HTTPException) as exc_info:
            await auth_service.handle_oauth_callback(
                provider="google", provider_account_id="sub-other", email="victim@example.com"
            )

        assert exc_info.value.status_code == 409
        assert mock_account_repo.get_by_provider.await_count == 2
        mock_session.add.assert_not_called()
        mock_session.commit.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_oauth_integrity_error_succeeds_when_same_user_already_linked(
        self, auth_service, mock_user_repo, mock_account_repo
    ):
        from sqlalchemy.exc import IntegrityError

        user = self._user(email="ok@example.com")
        mock_user_repo.get_by_email_ci.return_value = user
        mock_account_repo.get_oauth_providers.return_value = []
        mock_account_repo.get_by_provider.side_effect = [None, MagicMock(user_id=user.id)]
        mock_account_repo.create_oauth_account.side_effect = IntegrityError("stmt", {}, Exception("dup"))

        with patch("app.services.users.auth_service.create_access_token", return_value="tok"):
            result_user, token = await auth_service.handle_oauth_callback(
                provider="google", provider_account_id="sub1", email="ok@example.com"
            )

        assert result_user is user
        assert token == "tok"
        assert mock_account_repo.get_by_provider.await_count == 2

    @pytest.mark.asyncio
    async def test_issue_session_scopes_expired_session_delete_to_current_user(
        self, auth_service, mock_session
    ):
        user = self._user()

        with patch("app.services.users.auth_service.create_access_token", return_value="tok"):
            token = await auth_service._issue_session(user)

        assert token == "tok"
        delete_stmts = [
            call.args[0]
            for call in mock_session.execute.await_args_list
            if getattr(call.args[0], "table", None) is not None and call.args[0].table.name == "sessions"
        ]
        assert len(delete_stmts) == 1
        compiled = delete_stmts[0].compile()
        sql = str(compiled)
        assert "sessions.user_id" in sql
        assert "sessions.expires_at" in sql
        assert user.id in compiled.params.values()
