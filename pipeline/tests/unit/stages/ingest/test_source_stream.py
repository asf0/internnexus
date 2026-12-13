from __future__ import annotations

import asyncio
import threading

import pytest

from pipeline.stages.ingest import source_stream


@pytest.fixture(autouse=True)
def _no_404_cache(monkeypatch):
    monkeypatch.setattr(source_stream, "load_slug_404_cache", lambda: {})
    monkeypatch.setattr(source_stream, "save_slug_404_cache", lambda cache: None)


def _stream(slugs, fetch, *, chunk_size, concurrency):
    return source_stream.fetch_source_jobs_streamed(
        "Greenhouse",
        slugs,
        fetch,
        chunk_size=chunk_size,
        api_fetch_concurrency=concurrency,
        not_found_cooldown_hours=1,
    )


@pytest.mark.asyncio
async def test_slow_board_does_not_hold_back_the_rest():
    slugs = ["slow"] + [f"s{i}" for i in range(20)]
    release = threading.Event()
    slow_waited_out = []

    def fetch(slug):
        if slug == "slow":
            # Under fixed chunks every other board waits for this one, so the
            # consumer never sets the event and the wait times out.
            slow_waited_out.append(not release.wait(timeout=5))
        return []

    seen = []
    async for board in _stream(slugs, fetch, chunk_size=5, concurrency=2):
        seen.append(board.slug)
        if len(seen) == len(slugs) - 1:
            release.set()

    assert slow_waited_out == [False]
    assert seen[-1] == "slow"
    assert sorted(seen) == sorted(slugs)


@pytest.mark.asyncio
async def test_window_bounds_boards_started_but_not_consumed():
    slugs = [f"s{i}" for i in range(40)]
    lock = threading.Lock()
    started = 0
    consumed = 0
    max_outstanding = 0

    def fetch(slug):
        nonlocal started, max_outstanding
        with lock:
            started += 1
            max_outstanding = max(max_outstanding, started - consumed)
        return []

    async for _board in _stream(slugs, fetch, chunk_size=4, concurrency=3):
        await asyncio.sleep(0.005)  # stands in for the DB write; fetches keep running
        with lock:
            consumed += 1

    assert consumed == len(slugs)
    # The window, plus the board currently being ingested.
    assert max_outstanding <= 4 + 1


@pytest.mark.asyncio
async def test_abandoned_stream_cancels_pending_fetches():
    slugs = [f"s{i}" for i in range(10)]
    calls = []

    def fetch(slug):
        calls.append(slug)
        return []

    stream = _stream(slugs, fetch, chunk_size=3, concurrency=1)
    first = await anext(stream)
    await stream.aclose()

    assert first.slug in slugs
    # Only the first window was ever scheduled; the rest never started.
    assert len(calls) <= 6


@pytest.mark.asyncio
async def test_consumer_error_with_aclosing_cancels_queued_fetches():
    from contextlib import aclosing

    slugs = [f"s{i}" for i in range(30)]
    calls = []

    def fetch(slug):
        calls.append(slug)
        return []

    with pytest.raises(RuntimeError):
        async with aclosing(_stream(slugs, fetch, chunk_size=5, concurrency=1)) as boards:
            async for _board in boards:
                raise RuntimeError("ingest failed")

    started = len(calls)
    await asyncio.sleep(0.1)
    assert len(calls) == started
    assert started < len(slugs)
