"""Slow reads are limited, and waiting for a turn costs no database connection."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.infra import db


@pytest.fixture
def slots(monkeypatch: pytest.MonkeyPatch) -> asyncio.Semaphore:
    fresh = asyncio.Semaphore(db.MAX_CONCURRENT_HEAVY_QUERIES)
    monkeypatch.setattr(db, "_heavy_query_slots", fresh)
    return fresh


async def test_sessions_open_only_once_a_slot_is_held(slots) -> None:
    open_now = peak = total = 0

    @asynccontextmanager
    async def factory():
        nonlocal open_now, peak, total
        open_now += 1
        total += 1
        peak = max(peak, open_now)
        yield AsyncMock()
        open_now -= 1

    async def query() -> None:
        async with db.heavy_query_session(factory):
            await asyncio.sleep(0.005)

    await asyncio.gather(*(query() for _ in range(12)))

    assert (total, peak) == (12, db.MAX_CONCURRENT_HEAVY_QUERIES)
    assert open_now == 0


async def test_waiting_too_long_is_a_503_and_errors_free_the_slot(slots, monkeypatch) -> None:
    @asynccontextmanager
    async def factory():
        yield AsyncMock()

    for _ in range(db.MAX_CONCURRENT_HEAVY_QUERIES + 1):
        with pytest.raises(ValueError):
            async with db.heavy_query_session(factory):
                raise ValueError

    monkeypatch.setattr(db, "HEAVY_QUERY_WAIT_SECONDS", 0.01)
    for _ in range(db.MAX_CONCURRENT_HEAVY_QUERIES):
        await slots.acquire()
    with pytest.raises(HTTPException) as busy:
        async with db.heavy_query_session(factory):
            pass
    assert busy.value.status_code == 503


def test_the_limit_leaves_room_in_the_pool() -> None:
    assert db.MAX_CONCURRENT_HEAVY_QUERIES < db.settings.db_pool_size + db.settings.db_max_overflow


def test_a_statement_may_run_longer_than_the_slowest_known_good_query() -> None:
    """Filtered counts have taken up to 43 s in production (AGENTS.md); the app role allows 60 s."""
    assert 43 < db.HEAVY_QUERY_TIMEOUT_SECONDS < 60


def test_one_client_cannot_hold_every_slot_and_is_forgotten_afterwards() -> None:
    assert db.MAX_HEAVY_REQUESTS_PER_CLIENT < db.MAX_CONCURRENT_HEAVY_QUERIES

    turns = db.heavy_request_turns("client-a")
    assert db.heavy_request_turns("client-a") is turns
    assert db.heavy_request_turns("client-b") is not turns
    assert "client-a" in db._client_turns
    del turns
    assert "client-a" not in db._client_turns


async def test_text_search_batches_planning_set_config_into_one_query(slots) -> None:
    session = AsyncMock()

    @asynccontextmanager
    async def factory():
        yield session

    async with db.heavy_query_session(factory, text_search=True):
        pass

    assert session.execute.await_count == 2
