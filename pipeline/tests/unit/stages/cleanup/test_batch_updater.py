"""Unit tests for cleanup_locations batch updater (B-0155)."""

from __future__ import annotations

from typing import cast
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from pipeline.stages.cleanup import batch_updater


@pytest.mark.asyncio
async def test_cleanup_locations_test_mode_skips_database_mutations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """test_mode=True must not run _normalize_existing_states, fill_filter_fields, or commit."""
    session = AsyncMock(spec=AsyncSession)
    normalize_mock = AsyncMock(side_effect=AssertionError("_normalize_existing_states must not run in test_mode"))
    fill_mock = AsyncMock(side_effect=AssertionError("fill_filter_fields must not run in test_mode"))
    prod_mock = AsyncMock(side_effect=AssertionError("production mode must not run in test_mode"))
    test_mode_mock = AsyncMock(return_value=42)

    monkeypatch.setattr(batch_updater, "_normalize_existing_states", normalize_mock)
    monkeypatch.setattr(batch_updater, "fill_filter_fields", fill_mock)
    monkeypatch.setattr(batch_updater, "_process_production_mode_chunked", prod_mock)
    monkeypatch.setattr(batch_updater, "_process_test_mode_chunked", test_mode_mock)

    count = await batch_updater.cleanup_locations(
        session=cast(AsyncSession, session),
        test_mode=True,
        limit=10,
    )

    assert count == 42
    normalize_mock.assert_not_awaited()
    fill_mock.assert_not_awaited()
    prod_mock.assert_not_awaited()
    test_mode_mock.assert_awaited_once()
    session.execute.assert_not_awaited()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_cleanup_locations_production_mode_runs_normalization_and_fill(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """test_mode=False runs state normalization, filter-field fill, and production chunked updates."""
    session = AsyncMock(spec=AsyncSession)
    call_order: list[str] = []

    async def _fake_normalize(*_args, **_kwargs) -> int:
        call_order.append("normalize")
        return 3

    async def _fake_fill(*_args, **_kwargs) -> int:
        call_order.append("fill")
        return 2

    async def _fake_prod(*_args, **_kwargs) -> int:
        call_order.append("prod")
        return 17

    test_mode_mock = AsyncMock(side_effect=AssertionError("test mode must not run when test_mode=False"))

    monkeypatch.setattr(batch_updater, "_normalize_existing_states", _fake_normalize)
    monkeypatch.setattr(batch_updater, "fill_filter_fields", _fake_fill)
    monkeypatch.setattr(batch_updater, "_process_production_mode_chunked", _fake_prod)
    monkeypatch.setattr(batch_updater, "_process_test_mode_chunked", test_mode_mock)

    count = await batch_updater.cleanup_locations(
        session=cast(AsyncSession, session),
        test_mode=False,
    )

    assert count == 17
    assert call_order == ["normalize", "fill", "prod"]
    test_mode_mock.assert_not_awaited()
