"""Unit tests for base repository."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from app.models import User
from app.repositories.base import BaseRepository


class TestBaseRepository:
    """Test suite for BaseRepository."""

    @pytest.fixture
    def mock_session(self):
        session = AsyncMock()
        session.get = AsyncMock()
        session.add = MagicMock()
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
        mock_session.get.return_value = mock_user

        result = await repository.get_by_id(test_id)

        assert result == mock_user
        mock_session.get.assert_awaited_once_with(User, test_id)

    @pytest.mark.asyncio
    async def test_get_by_id_not_found(self, repository, mock_session):
        test_id = uuid4()
        mock_session.get.return_value = None

        result = await repository.get_by_id(test_id)

        assert result is None
        mock_session.get.assert_awaited_once_with(User, test_id)

    @pytest.mark.asyncio
    async def test_create(self, repository, mock_session):
        with patch.object(User, "__init__", return_value=None) as mock_init:
            result = await repository.create(email="test@example.com", name="Test User")

        assert isinstance(result, User)
        mock_init.assert_called_once_with(email="test@example.com", name="Test User")
        mock_session.add.assert_called_once_with(result)
        mock_session.flush.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_refresh(self, repository, mock_session):
        mock_user = MagicMock(spec=User)

        result = await repository.refresh(mock_user)

        mock_session.refresh.assert_awaited_once_with(mock_user)
        assert result == mock_user
