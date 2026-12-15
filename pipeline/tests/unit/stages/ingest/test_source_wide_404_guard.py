from __future__ import annotations

import time

import httpx
import pytest

from pipeline.domain.sync_result import SourceFetchStats
from pipeline.stages.ingest import source_stream


def _404() -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "https://example.com/jobs")
    return httpx.HTTPStatusError("nf", request=request, response=httpx.Response(404, request=request))


async def _run(monkeypatch, slugs, cache, missing):
    saved: dict = {}
    monkeypatch.setattr(source_stream, "load_slug_404_cache", lambda: {"greenhouse": cache})
    monkeypatch.setattr(source_stream, "save_source_404_cache", lambda source, entries: saved.update({source: dict(entries)}))

    def fetch(slug):
        if slug in missing:
            raise _404()
        return []

    stats = SourceFetchStats(source="greenhouse", configured_slugs=len(slugs))
    boards = [
        b
        async for b in source_stream.fetch_source_jobs_streamed(
            "Greenhouse",
            slugs,
            fetch,
            chunk_size=5,
            api_fetch_concurrency=2,
            not_found_cooldown_hours=1,
            stats=stats,
        )
    ]
    return boards, stats, saved


@pytest.mark.asyncio
async def test_provider_wide_404_does_not_confirm_retirement(monkeypatch):
    slugs = [f"s{i}" for i in range(12)]
    expired = time.time() - 10
    cache = {s: expired for s in slugs}  # first 404 already recorded, now expired
    boards, stats, saved = await _run(monkeypatch, slugs, cache, set(slugs))

    assert {b.error["error_type"] for b in boards} == {"http_404"}
    assert not stats.complete
    assert all(v > 0 for v in saved["greenhouse"].values())


@pytest.mark.asyncio
async def test_isolated_404_is_still_confirmed(monkeypatch):
    slugs = [f"s{i}" for i in range(12)]
    cache = {"s0": time.time() - 10}
    boards, stats, saved = await _run(monkeypatch, slugs, cache, {"s0"})

    by_slug = {b.slug: b for b in boards}
    assert by_slug["s0"].error["error_type"] == "http_404_confirmed"
    assert stats.complete
    assert saved["greenhouse"]["s0"] < 0


@pytest.mark.asyncio
async def test_staggered_cooldowns_still_trip_guard(monkeypatch):
    slugs = [f"s{i}" for i in range(12)]
    now = time.time()
    # Half expired (refetched, 404 again), half still cooling down from the same outage.
    cache = {s: (now - 10 if i < 5 else now + 3600) for i, s in enumerate(slugs)}
    boards, stats, saved = await _run(monkeypatch, slugs, cache, set(slugs))

    fetched_404 = [b for b in boards if b.slug in slugs[:5]]
    assert {b.error["error_type"] for b in fetched_404} == {"http_404"}
    assert all(saved["greenhouse"][s] > 0 for s in slugs[:5])
