from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import cast
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from pipeline.stages.ingest import fetch_all as pipeline
from pipeline.stages.ingest import board_processing, source_stream
from pipeline.domain import JobSchema

_ALL_CLIENT_ATTRS = (
    "GreenhouseClient",
    "LeverClient",
    "AshbyClient",
    "RecruiteeClient",
    "WorkableClient",
    "RipplingClient",
    "SmartRecruitersClient",
)


class _NoopSession:
    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


@pytest.fixture(autouse=True)
def _isolate_ingest_io(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent response-cache disk writes and real DB/roster lookups during lifecycle tests."""

    async def _empty_dict(*_args, **_kwargs):
        return {}

    monkeypatch.setattr(pipeline, "load_response_cache", lambda: {})
    monkeypatch.setattr(pipeline, "save_response_cache", lambda _cache: None)
    monkeypatch.setattr(pipeline, "load_settled_board_hashes", _empty_dict)
    monkeypatch.setattr(pipeline, "load_settled_empty_boards", _empty_dict)
    monkeypatch.setattr(pipeline, "load_settled_dormant_boards", _empty_dict)
    monkeypatch.setattr(pipeline, "get_roster_slugs", lambda _key: [])
    for attr in _ALL_CLIENT_ATTRS:
        monkeypatch.setattr(pipeline, attr, lambda *_args, **_kwargs: _FakeClient())


class _FakeClient:
    def __init__(self, _timeout_seconds: float = 20.0):
        self.closed = False

    def close(self) -> None:
        self.closed = True

    def clear_known_postings(self) -> None:
        return None

    def fetch_jobs(self, slug: str):
        return [
            JobSchema(
                source="greenhouse",
                title="Engineer",
                company=slug,
                location="Remote",
                apply_url=f"https://example.com/{slug}",
                description_text="desc",
            )
        ]


@pytest.mark.asyncio
async def test_streamed_ingest_closes_clients_on_success(monkeypatch):
    clients: list[_FakeClient] = []

    def _client_factory(*_args, **_kwargs):
        client = _FakeClient()
        clients.append(client)
        return client

    for attr in _ALL_CLIENT_ATTRS:
        monkeypatch.setattr(pipeline, attr, _client_factory)
    monkeypatch.setattr(pipeline, "get_greenhouse_slugs", lambda: [])
    monkeypatch.setattr(pipeline, "get_lever_slugs", lambda: [])
    monkeypatch.setattr(pipeline, "get_lever_eu_slugs", lambda: [])
    monkeypatch.setattr(pipeline, "get_ashby_slugs", lambda: [])
    monkeypatch.setattr(source_stream, "load_slug_404_cache", lambda: {})
    monkeypatch.setattr(source_stream, "save_source_404_cache", lambda _source, _entries: None)

    async def _bootstrap_complete(_db):
        return True

    monkeypatch.setattr(pipeline, "is_bootstrap_complete", _bootstrap_complete)

    result = await pipeline.fetch_and_ingest_streamed(
        cast(AsyncSession, _NoopSession()),
        chunk_size=10,
        upsert_batch_size=10,
        api_fetch_concurrency=1,
        not_found_cooldown_hours=1,
        sync_id=uuid4(),
    )

    assert result.total_fetched == 0
    assert len(clients) == 7
    assert all(client.closed for client in clients)


@pytest.mark.asyncio
async def test_streamed_ingest_survives_a_board_failure_and_closes_clients(monkeypatch):
    clients: list[_FakeClient] = []

    def _client_factory(*_args, **_kwargs):
        client = _FakeClient()
        clients.append(client)
        return client

    for attr in _ALL_CLIENT_ATTRS:
        monkeypatch.setattr(pipeline, attr, _client_factory)

    monkeypatch.setattr(pipeline, "get_greenhouse_slugs", lambda: ["acme"])
    monkeypatch.setattr(pipeline, "get_lever_slugs", lambda: [])
    monkeypatch.setattr(pipeline, "get_lever_eu_slugs", lambda: [])
    monkeypatch.setattr(pipeline, "get_ashby_slugs", lambda: [])
    monkeypatch.setattr(source_stream, "load_slug_404_cache", lambda: {})
    monkeypatch.setattr(source_stream, "save_source_404_cache", lambda _source, _entries: None)

    async def _bootstrap_incomplete(_db):
        return False

    monkeypatch.setattr(pipeline, "is_bootstrap_complete", _bootstrap_incomplete)

    async def _fail_upsert(*_args, **_kwargs):
        raise RuntimeError("upsert failed")

    monkeypatch.setattr(board_processing, "upsert_jobs", _fail_upsert)

    rollbacks = []

    async def _rollback():
        rollbacks.append(1)

    async def _commit():
        return None

    result = await pipeline.fetch_and_ingest_streamed(
        cast(AsyncSession, SimpleNamespace(commit=_commit, rollback=_rollback)),
        chunk_size=10,
        upsert_batch_size=10,
        api_fetch_concurrency=1,
        not_found_cooldown_hours=1,
        sync_id=uuid4(),
    )

    # The board error is contained: rolled back, counted, source marked incomplete.
    assert rollbacks == [1]
    assert result.boards_incomplete == 1
    assert result.boards_failed == 1
    assert result.source_complete["greenhouse"] is False
    assert len(clients) == 7
    assert all(client.closed for client in clients)


@pytest.mark.asyncio
async def test_streamed_ingest_fetches_eu_lever_slugs_through_eu_aware_client(monkeypatch):
    lever_kwargs: list[dict] = []
    slugs_by_source: dict[str, list[str]] = {}

    def _lever_factory(*_args, **kwargs):
        lever_kwargs.append(kwargs)
        return _FakeClient()

    async def _fake_stream(*, source_name, slugs, **_kwargs):
        slugs_by_source[source_name] = list(slugs)
        return
        yield  # pragma: no cover - makes this an async generator

    monkeypatch.setattr(pipeline, "LeverClient", _lever_factory)
    monkeypatch.setattr(pipeline, "get_greenhouse_slugs", lambda: [])
    monkeypatch.setattr(pipeline, "get_lever_slugs", lambda: ["stripe"])
    monkeypatch.setattr(pipeline, "get_lever_eu_slugs", lambda: ["aavelabs"])
    monkeypatch.setattr(pipeline, "get_ashby_slugs", lambda: [])
    monkeypatch.setattr(pipeline, "fetch_source_jobs_streamed", _fake_stream)

    async def _bootstrap_complete(_db):
        return True

    monkeypatch.setattr(pipeline, "is_bootstrap_complete", _bootstrap_complete)

    result = await pipeline.fetch_and_ingest_streamed(
        cast(AsyncSession, _NoopSession()),
        chunk_size=10,
        upsert_batch_size=10,
        api_fetch_concurrency=1,
        not_found_cooldown_hours=1,
        sync_id=uuid4(),
    )

    assert slugs_by_source["Lever"] == ["stripe", "aavelabs"]
    # Only sources with slugs count toward the bootstrap "no jobs fetched" rule.
    assert result.configured_sources == ("lever",)
    assert lever_kwargs == [{"eu_slugs": ["aavelabs"]}]


@pytest.mark.asyncio
async def test_streamed_ingest_closes_clients_on_cancellation(monkeypatch):
    clients: list[_FakeClient] = []

    def _client_factory(*_args, **_kwargs):
        client = _FakeClient()
        clients.append(client)
        return client

    for attr in _ALL_CLIENT_ATTRS:
        monkeypatch.setattr(pipeline, attr, _client_factory)

    monkeypatch.setattr(pipeline, "get_greenhouse_slugs", lambda: ["acme"])
    monkeypatch.setattr(pipeline, "get_lever_slugs", lambda: [])
    monkeypatch.setattr(pipeline, "get_lever_eu_slugs", lambda: [])
    monkeypatch.setattr(pipeline, "get_ashby_slugs", lambda: [])
    monkeypatch.setattr(source_stream, "load_slug_404_cache", lambda: {})
    monkeypatch.setattr(source_stream, "save_source_404_cache", lambda _source, _entries: None)

    async def _bootstrap_incomplete(_db):
        return False

    monkeypatch.setattr(pipeline, "is_bootstrap_complete", _bootstrap_incomplete)

    async def _fail_upsert(*_args, **_kwargs):
        raise asyncio.CancelledError

    monkeypatch.setattr(board_processing, "upsert_jobs", _fail_upsert)

    with pytest.raises(asyncio.CancelledError):
        await pipeline.fetch_and_ingest_streamed(
            cast(AsyncSession, _NoopSession()),
            chunk_size=10,
            upsert_batch_size=10,
            api_fetch_concurrency=1,
            not_found_cooldown_hours=1,
            sync_id=uuid4(),
        )

    assert len(clients) == 7
    assert all(client.closed for client in clients)


@pytest.mark.asyncio
async def test_partial_bootstrap_board_makes_its_source_incomplete(monkeypatch):
    from pipeline.stages.ingest.source_stream import BoardFetchResult

    async def _stream(**kwargs):
        if kwargs["source_name"] == "Greenhouse":
            yield BoardFetchResult("greenhouse", "acme", [], partial=True)
        return
        yield

    monkeypatch.setattr(pipeline, "get_greenhouse_slugs", lambda: ["acme"])
    monkeypatch.setattr(pipeline, "get_lever_slugs", lambda: [])
    monkeypatch.setattr(pipeline, "get_lever_eu_slugs", lambda: [])
    monkeypatch.setattr(pipeline, "get_ashby_slugs", lambda: [])
    monkeypatch.setattr(pipeline, "fetch_source_jobs_streamed", _stream)

    async def _bootstrap_incomplete(_db):
        return False

    monkeypatch.setattr(pipeline, "is_bootstrap_complete", _bootstrap_incomplete)

    result = await pipeline.fetch_and_ingest_streamed(
        cast(AsyncSession, _NoopSession()),
        chunk_size=10,
        upsert_batch_size=10,
        api_fetch_concurrency=1,
        not_found_cooldown_hours=1,
        sync_id=uuid4(),
    )

    assert result.source_complete["greenhouse"] is False
    assert result.boards_incomplete == 1


@pytest.mark.asyncio
async def test_streamed_ingest_closes_clients_if_is_bootstrap_complete_raises(monkeypatch):
    clients: list[_FakeClient] = []

    def _client_factory(*_args, **_kwargs):
        client = _FakeClient()
        clients.append(client)
        return client

    for attr in (
        "GreenhouseClient",
        "LeverClient",
        "AshbyClient",
        "RecruiteeClient",
        "WorkableClient",
        "RipplingClient",
        "SmartRecruitersClient",
    ):
        monkeypatch.setattr(pipeline, attr, _client_factory)
    monkeypatch.setattr(pipeline, "get_greenhouse_slugs", lambda: [])
    monkeypatch.setattr(pipeline, "get_lever_slugs", lambda: [])
    monkeypatch.setattr(pipeline, "get_lever_eu_slugs", lambda: [])
    monkeypatch.setattr(pipeline, "get_ashby_slugs", lambda: [])
    monkeypatch.setattr(pipeline, "get_roster_slugs", lambda _k: [])

    async def _boom(_db):
        raise RuntimeError("db error during bootstrap check")

    monkeypatch.setattr(pipeline, "is_bootstrap_complete", _boom)

    with pytest.raises(RuntimeError, match="db error during bootstrap check"):
        await pipeline.fetch_and_ingest_streamed(
            cast(AsyncSession, object()),
            chunk_size=10,
            upsert_batch_size=10,
            api_fetch_concurrency=1,
            not_found_cooldown_hours=1,
            sync_id=uuid4(),
        )

    assert len(clients) == 7
    assert all(client.closed for client in clients)


@pytest.mark.asyncio
async def test_streamed_ingest_commits_bootstrap_read_before_http_fetches(monkeypatch):
    events: list[str] = []

    async def _bootstrap_incomplete(_db):
        events.append("bootstrap_query")
        return False

    async def _commit():
        events.append("commit")

    async def _stream(**kwargs):
        if kwargs["source_name"] == "Greenhouse":
            events.append("fetch_started")
        return
        yield

    monkeypatch.setattr(pipeline, "GreenhouseClient", lambda *a, **k: _FakeClient())
    monkeypatch.setattr(pipeline, "LeverClient", lambda *a, **k: _FakeClient())
    monkeypatch.setattr(pipeline, "AshbyClient", lambda *a, **k: _FakeClient())
    monkeypatch.setattr(pipeline, "RecruiteeClient", lambda *a, **k: _FakeClient())
    monkeypatch.setattr(pipeline, "WorkableClient", lambda *a, **k: _FakeClient())
    monkeypatch.setattr(pipeline, "RipplingClient", lambda *a, **k: _FakeClient())
    monkeypatch.setattr(pipeline, "SmartRecruitersClient", lambda *a, **k: _FakeClient())
    monkeypatch.setattr(pipeline, "get_greenhouse_slugs", lambda: ["acme"])
    monkeypatch.setattr(pipeline, "get_lever_slugs", lambda: [])
    monkeypatch.setattr(pipeline, "get_lever_eu_slugs", lambda: [])
    monkeypatch.setattr(pipeline, "get_ashby_slugs", lambda: [])
    monkeypatch.setattr(pipeline, "get_roster_slugs", lambda _k: [])
    monkeypatch.setattr(pipeline, "is_bootstrap_complete", _bootstrap_incomplete)
    monkeypatch.setattr(pipeline, "fetch_source_jobs_streamed", _stream)

    await pipeline.fetch_and_ingest_streamed(
        cast(AsyncSession, SimpleNamespace(commit=_commit)),
        chunk_size=10,
        upsert_batch_size=10,
        api_fetch_concurrency=1,
        not_found_cooldown_hours=1,
        sync_id=uuid4(),
    )

    assert events == ["bootstrap_query", "commit", "fetch_started"]
