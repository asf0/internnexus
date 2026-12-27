"""Unit tests for base repository."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from app.models import User
from app.repositories.base import BaseRepository


class TestBaseRepository:
    """Test suite for BaseRepository."""

    @pytest.fixture
    def mock_session(self):
        session = AsyncMock()
        session.execute = AsyncMock()
        session.add = MagicMock()
        session.delete = AsyncMock()
        session.flush = AsyncMock()
        session.refresh = AsyncMock()
        return session

    @pytest.fixture
    def repository(self, mock_session):
        return BaseRepository(User, mock_session)

    @pytest.mark.asyncio
    async def test_get_by_id_found(self, repository, mock_session):
        test_id = uuid4()
        mock_user = MagicMock(spec=User)
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = mock_user
        mock_session.execute.return_value = mock_result

        result = await repository.get_by_id(test_id)

        assert result == mock_user
        mock_session.execute.assert_awaited_once()
        compiled = mock_session.execute.await_args.args[0].compile(dialect=postgresql.dialect())
        assert "WHERE users.id = %(id_1)s" in str(compiled)
        assert compiled.params["id_1"] == test_id

    @pytest.mark.asyncio
    async def test_get_by_id_not_found(self, repository, mock_session):
        test_id = uuid4()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None
        mock_session.execute.return_value = mock_result

        result = await repository.get_by_id(test_id)

        assert result is None
        mock_session.execute.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_get_all(self, repository, mock_session):
        mock_users = [MagicMock(spec=User), MagicMock(spec=User)]
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = mock_users
        mock_session.execute.return_value = mock_result

        result = await repository.get_all(limit=10, offset=20)

        assert result == mock_users
        mock_session.execute.assert_awaited_once()
        compiled = mock_session.execute.await_args.args[0].compile(dialect=postgresql.dialect())
        sql = str(compiled)
        assert "LIMIT %(param_1)s" in sql
        assert "OFFSET %(param_2)s" in sql
        assert compiled.params["param_1"] == 10
        assert compiled.params["param_2"] == 20

    @pytest.mark.asyncio
    async def test_create(self, repository, mock_session):
        with patch.object(User, "__init__", return_value=None) as mock_init:
            result = await repository.create(email="test@example.com", name="Test User")

        assert isinstance(result, User)
        mock_init.assert_called_once_with(email="test@example.com", name="Test User")
        mock_session.add.assert_called_once_with(result)
        mock_session.flush.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_update(self, repository, mock_session):
        instance = SimpleNamespace(name="Old Name", email="old@example.com")

        result = await repository.update(instance, name="New Name", email="new@example.com")

        assert result is instance
        assert instance.name == "New Name"
        assert instance.email == "new@example.com"
        mock_session.flush.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_update_ignores_invalid_fields(self, repository, mock_session):
        instance = SimpleNamespace(name="Old Name")

        result = await repository.update(instance, name="New Name", invalid_field="ignored")

        assert result is instance
        assert instance.name == "New Name"
        assert not hasattr(instance, "invalid_field")
        mock_session.flush.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_delete(self, repository, mock_session):
        mock_user = MagicMock(spec=User)

        await repository.delete(mock_user)

        mock_session.delete.assert_awaited_once_with(mock_user)

    @pytest.mark.asyncio
    async def test_refresh(self, repository, mock_session):
        mock_user = MagicMock(spec=User)

        result = await repository.refresh(mock_user)

        mock_session.refresh.assert_awaited_once_with(mock_user)
        assert result == mock_user
