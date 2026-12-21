"""Loading stored SmartRecruiters postings before the source is fetched."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from pipeline.stages.ingest import fetch_all
from pipeline.stages.ingest.sources.smartrecruiters import SmartRecruitersClient, posting_signature

RELEASED = datetime(2026, 5, 16, 22, 8, 22, tzinfo=timezone.utc)


class _Session:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def commit(self) -> None:
        self.calls.append("commit")

    async def rollback(self) -> None:
        self.calls.append("rollback")


@pytest.mark.asyncio
async def test_stored_postings_become_known_signatures(monkeypatch) -> None:
    async def _rows(_db, source):
        assert source == "smartrecruiters"
        yield "Acme", "https://jobs.smartrecruiters.com/Acme/11-intern", RELEASED, "Intern"
        yield "Acme", "https://example.com/not-smartrecruiters", RELEASED, "Other"

    monkeypatch.setattr(fetch_all, "iter_settled_member_jobs", _rows)
    session = _Session()
    with SmartRecruitersClient() as client:
        await fetch_all._skip_unchanged_smartrecruiters_postings(session, client, refresh_days=7)  # type: ignore[arg-type]
        assert client._known == {posting_signature("Acme", "11", RELEASED, "Intern")}
    assert session.calls == ["commit"]


@pytest.mark.asyncio
async def test_unreadable_stored_postings_fall_back_to_fetching_everything(monkeypatch) -> None:
    async def _rows(_db, _source):
        yield "Acme", "https://jobs.smartrecruiters.com/Acme/11-intern", RELEASED, "Intern"
        raise RuntimeError("connection lost")

    monkeypatch.setattr(fetch_all, "iter_settled_member_jobs", _rows)
    session = _Session()
    with SmartRecruitersClient() as client:
        await fetch_all._skip_unchanged_smartrecruiters_postings(session, client, refresh_days=7)  # type: ignore[arg-type]
        assert not client._known
    assert session.calls == ["rollback"]


@pytest.mark.asyncio
@pytest.mark.parametrize("refresh_days", [0, 1])
async def test_disabled_refresh_reads_nothing(monkeypatch, refresh_days) -> None:
    def _rows(*_a):
        raise AssertionError("must not query")

    monkeypatch.setattr(fetch_all, "iter_settled_member_jobs", _rows)
    session = _Session()
    with SmartRecruitersClient() as client:
        await fetch_all._skip_unchanged_smartrecruiters_postings(session, client, refresh_days=refresh_days)  # type: ignore[arg-type]
        assert not client._known
    assert session.calls == []


class _RecordingClient:
    """Stands in for every ATS client; records which ones were given known postings."""

    def __init__(self, *_args, **_kwargs) -> None:
        self.known_during_fetch: list[bool] = []
        self.known = False
        self.cleared = False

    def set_known_postings(self, _signatures, *, refresh_days: int) -> None:
        self.known = True

    def clear_known_postings(self) -> None:
        self.known = False
        self.cleared = True

    def close(self) -> None:
        pass

    def fetch_jobs(self, _slug: str):
        self.known_during_fetch.append(self.known)
        return []


@pytest.mark.asyncio
@pytest.mark.parametrize("bootstrap", [False, True])
async def test_only_smartrecruiters_gets_known_postings_and_never_in_bootstrap(monkeypatch, bootstrap) -> None:
    from typing import cast
    from uuid import uuid4

    from sqlalchemy.ext.asyncio import AsyncSession

    from pipeline.stages.ingest import source_stream

    clients: dict[str, _RecordingClient] = {}

    def _factory(name: str):
        def make(*args, **kwargs):
            clients[name] = _RecordingClient(*args, **kwargs)
            return clients[name]

        return make

    for name in ("Greenhouse", "Lever", "Ashby", "Recruitee", "Workable", "Rippling", "SmartRecruiters"):
        monkeypatch.setattr(fetch_all, f"{name}Client", _factory(name))
    for getter in ("get_greenhouse_slugs", "get_lever_slugs", "get_ashby_slugs"):
        monkeypatch.setattr(fetch_all, getter, lambda: ["acme"])
    monkeypatch.setattr(fetch_all, "get_lever_eu_slugs", lambda: [])
    monkeypatch.setattr(fetch_all, "get_roster_slugs", lambda _source: ["acme"])
    monkeypatch.setattr(source_stream, "load_slug_404_cache", lambda: {})
    monkeypatch.setattr(source_stream, "save_source_404_cache", lambda _source, _entries: None)

    async def _bootstrap_complete(_db):
        return not bootstrap

    async def _rows(_db, _source):
        yield "acme", "https://jobs.smartrecruiters.com/acme/1-intern", RELEASED, "Intern"

    async def _process(*_args, **_kwargs):
        return 0

    monkeypatch.setattr(fetch_all, "is_bootstrap_complete", _bootstrap_complete)
    monkeypatch.setattr(fetch_all, "iter_settled_member_jobs", _rows)
    monkeypatch.setattr(fetch_all, "process_ingest_board", _process)

    await fetch_all.fetch_and_ingest_streamed(
        cast(AsyncSession, _Session()),
        chunk_size=10,
        upsert_batch_size=10,
        api_fetch_concurrency=1,
        not_found_cooldown_hours=1,
        sync_id=uuid4(),
    )

    assert clients["SmartRecruiters"].known_during_fetch == [not bootstrap]
    assert clients["Rippling"].known_during_fetch == [not bootstrap]
    assert all(
        c.known_during_fetch == [False] for name, c in clients.items() if name not in {"SmartRecruiters", "Rippling"}
    )
    assert clients["SmartRecruiters"].cleared
    assert clients["Rippling"].cleared


# --- sources fetched concurrently ----------------------------------------------

_SOURCES = ("Greenhouse", "Lever", "Ashby", "Recruitee", "Workable", "Rippling", "SmartRecruiters")


def _patch_sources(monkeypatch, clients: dict) -> None:
    from pipeline.stages.ingest import source_stream

    def _factory(name: str):
        def make(*args, **kwargs):
            clients[name] = _RecordingClient(*args, **kwargs)
            return clients[name]

        return make

    for name in _SOURCES:
        monkeypatch.setattr(fetch_all, f"{name}Client", _factory(name))
    for getter in ("get_greenhouse_slugs", "get_lever_slugs", "get_ashby_slugs"):
        monkeypatch.setattr(fetch_all, getter, lambda: ["acme"])
    monkeypatch.setattr(fetch_all, "get_lever_eu_slugs", lambda: [])
    monkeypatch.setattr(fetch_all, "get_roster_slugs", lambda _source: ["acme"])
    monkeypatch.setattr(source_stream, "load_slug_404_cache", lambda: {})
    monkeypatch.setattr(source_stream, "save_source_404_cache", lambda _source, _entries: None)

    async def _bootstrap_complete(_db):
        return True

    async def _rows(_db, _source):
        return
        yield

    monkeypatch.setattr(fetch_all, "is_bootstrap_complete", _bootstrap_complete)
    monkeypatch.setattr(fetch_all, "iter_settled_member_jobs", _rows)


async def _ingest():
    from typing import cast
    from uuid import uuid4

    from sqlalchemy.ext.asyncio import AsyncSession

    return await fetch_all.fetch_and_ingest_streamed(
        cast(AsyncSession, _Session()),
        chunk_size=10,
        upsert_batch_size=10,
        api_fetch_concurrency=1,
        not_found_cooldown_hours=1,
        sync_id=uuid4(),
    )


@pytest.mark.asyncio
async def test_sources_are_fetched_at_the_same_time(monkeypatch) -> None:
    import threading

    clients: dict = {}
    _patch_sources(monkeypatch, clients)
    last_source_started = threading.Event()
    first_source_waited_out: list[bool] = []

    original = _RecordingClient.fetch_jobs

    def fetch_jobs(self, slug):
        if self is clients["Greenhouse"]:
            # Sequential sources would never start SmartRecruiters while this waits.
            first_source_waited_out.append(not last_source_started.wait(timeout=5))
        elif self is clients["SmartRecruiters"]:
            last_source_started.set()
        return original(self, slug)

    monkeypatch.setattr(_RecordingClient, "fetch_jobs", fetch_jobs)

    async def _process(*_args, **_kwargs):
        return 0

    monkeypatch.setattr(fetch_all, "process_ingest_board", _process)

    await _ingest()

    assert first_source_waited_out == [False]


@pytest.mark.asyncio
async def test_each_source_reports_its_own_totals(monkeypatch, caplog) -> None:
    import logging

    from pipeline.stages.ingest.source_stream import BoardFetchResult

    clients: dict = {}
    _patch_sources(monkeypatch, clients)
    boards_per_source = {name: index + 1 for index, name in enumerate(_SOURCES)}

    def _stream(*, source_name, stats, **_kwargs):
        async def generate():
            for n in range(boards_per_source[source_name]):
                yield BoardFetchResult(source_name.lower(), f"{source_name}-{n}", [])
                await asyncio.sleep(0)

        return generate()

    async def _process(_db, board, **_kwargs):
        return 10 if board.source == "greenhouse" else 1

    monkeypatch.setattr(fetch_all, "fetch_source_jobs_streamed", _stream)
    monkeypatch.setattr(fetch_all, "process_ingest_board", _process)

    with caplog.at_level(logging.INFO, logger=fetch_all.__name__):
        result = await _ingest()

    fetched = {r.getMessage().rsplit(" in ", 1)[0] for r in caplog.records if r.getMessage().startswith("Fetched ")}
    expected = {
        f"Fetched {count * (10 if name == 'Greenhouse' else 1)} {name} jobs from {count} board(s)"
        for name, count in boards_per_source.items()
    }
    assert fetched == expected
    assert set(result.source_timings) == {name.lower() for name in _SOURCES}


@pytest.mark.asyncio
async def test_a_failing_source_stops_the_others_and_closes_their_streams(monkeypatch) -> None:
    clients: dict = {}
    _patch_sources(monkeypatch, clients)
    closed: list[str] = []

    def _stream(*, source_name, **_kwargs):
        async def generate():
            try:
                if source_name == "Ashby":
                    raise RuntimeError("ashby exploded")
                while True:
                    await asyncio.sleep(3600)
                    yield  # pragma: no cover
            finally:
                closed.append(source_name)

        return generate()

    monkeypatch.setattr(fetch_all, "fetch_source_jobs_streamed", _stream)

    with pytest.raises(RuntimeError, match="ashby exploded"):
        await asyncio.wait_for(_ingest(), timeout=5)

    assert sorted(closed) == sorted(_SOURCES)
    assert clients["SmartRecruiters"].cleared


VERIFIED = datetime(2026, 12, 1, tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_load_settled_empty_boards_groups_by_source_and_commits(monkeypatch) -> None:
    async def _load(_db, sources):
        assert sources == ("workable", "greenhouse")
        return {("workable", "empty-co"): VERIFIED, ("greenhouse", "zero-co"): None}

    monkeypatch.setattr(fetch_all, "load_settled_empty_boards", _load)
    session = _Session()

    grouped = await fetch_all._load_settled_empty_boards_by_source(
        session, ("workable", "greenhouse"), refresh_days=7  # type: ignore[arg-type]
    )
    assert grouped == {"workable": {"empty-co": VERIFIED}, "greenhouse": {"zero-co": None}}
    assert session.calls == ["commit"]


@pytest.mark.asyncio
async def test_load_settled_empty_boards_falls_back_on_error(monkeypatch) -> None:
    async def _boom(_db, _sources):
        raise RuntimeError("db unavailable")

    monkeypatch.setattr(fetch_all, "load_settled_empty_boards", _boom)
    session = _Session()

    grouped = await fetch_all._load_settled_empty_boards_by_source(
        session, ("workable",), refresh_days=7  # type: ignore[arg-type]
    )
    assert grouped == {}
    assert session.calls == ["rollback"]


@pytest.mark.asyncio
async def test_load_settled_dormant_boards_groups_and_commits(monkeypatch) -> None:
    async def _load(_db, sources, *, active_window_days):
        assert sources == ("workable",)
        assert active_window_days == 1
        return {("workable", "quiet-co"): (7, VERIFIED)}

    monkeypatch.setattr(fetch_all, "load_settled_dormant_boards", _load)
    session = _Session()

    grouped = await fetch_all._load_settled_dormant_boards_by_source(
        session, {"workable": 10, "greenhouse": 1}, active_window_days=1  # type: ignore[arg-type]
    )
    assert grouped == {"workable": {"quiet-co": (7, VERIFIED)}}
    assert session.calls == ["commit"]


@pytest.mark.asyncio
async def test_load_settled_dormant_boards_falls_back_on_error(monkeypatch) -> None:
    async def _boom(_db, _sources, *, active_window_days):
        raise RuntimeError("db unavailable")

    monkeypatch.setattr(fetch_all, "load_settled_dormant_boards", _boom)
    session = _Session()

    grouped = await fetch_all._load_settled_dormant_boards_by_source(
        session, {"workable": 10}, active_window_days=1  # type: ignore[arg-type]
    )
    assert grouped == {}
    assert session.calls == ["rollback"]


@pytest.mark.asyncio
async def test_a_refresh_cadence_applies_whatever_the_case_of_its_source_name(monkeypatch) -> None:
    """The sweep's grace ignores case, so the fetch has to as well."""
    cadences: dict[str, int] = {}

    async def _stream(*, source_name, dormant_board_refresh_days, **_kwargs):
        cadences[source_name] = dormant_board_refresh_days
        return
        yield

    async def _bootstrapped(_db) -> bool:
        return True

    async def _no_rows(_db, *_args, **_kwargs):
        return {}

    monkeypatch.setattr(fetch_all.get_config().ingest, "source_board_refresh_days", {"Workable": 10})
    monkeypatch.setattr(fetch_all, "is_bootstrap_complete", _bootstrapped)
    monkeypatch.setattr(fetch_all, "load_settled_empty_boards", _no_rows)
    monkeypatch.setattr(fetch_all, "load_settled_dormant_boards", _no_rows)
    monkeypatch.setattr(fetch_all, "load_response_cache", lambda: {})
    monkeypatch.setattr(fetch_all, "save_response_cache", lambda _cache: None)
    monkeypatch.setattr(fetch_all, "fetch_source_jobs_streamed", _stream)
    for name in ("get_greenhouse_slugs", "get_lever_slugs", "get_lever_eu_slugs", "get_ashby_slugs"):
        monkeypatch.setattr(fetch_all, name, lambda: [])
    monkeypatch.setattr(fetch_all, "get_roster_slugs", lambda source: ["acme"] if source == "workable" else [])

    await fetch_all.fetch_and_ingest_streamed(
        _Session(),  # type: ignore[arg-type]
        chunk_size=1,
        upsert_batch_size=1,
        api_fetch_concurrency=1,
        not_found_cooldown_hours=1,
        sync_id=uuid4(),
    )

    assert (cadences["Workable"], cadences["Greenhouse"]) == (10, 0)
