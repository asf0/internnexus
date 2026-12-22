"""Cached searches last for hours, and are dropped as soon as the jobs change."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from internnexus_core.locks import PIPELINE_RUN_LOCK_KEY
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.infra.cache import InMemoryCacheService, cache_service
from app.models import Admin, AdminRole, Job, JobSource, PipelineRun, PipelineRunStatus, SavedJob
from app.services.jobs import catalog_version
from tests.auth_helpers import oauth_sign_in

pytestmark = pytest.mark.integration

MINUTE = 60
HOUR = 3600
SEARCH = "/jobs?search=freshness"
READS = [SEARCH, "/jobs/filters/locations?search=freshness", "/jobs/filters/companies", "/jobs/filters/categories"]


def _job(**overrides) -> Job:
    values = {
        "id": uuid4(),
        "fingerprint": f"fresh-{uuid4()}",
        "source": JobSource.greenhouse,
        "title": "Freshness Engineer",
        "company": "Acme",
        "location": "Berlin",
        "country": "Germany",
        "job_category": "freshness",
        "apply_url": "https://example.com/apply",
        "description_text": "desc",
        "is_active": True,
        "posted_at": datetime.now(timezone.utc) - timedelta(hours=1),
    }
    values.update(overrides)
    return Job(**values)


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The caches' clock, which only moves when a test says so."""
    clock = SimpleNamespace(now=1_000.0)
    monkeypatch.setattr(cache_service, "time", SimpleNamespace(monotonic=lambda: clock.now))
    monkeypatch.setattr(catalog_version, "monotonic", lambda: clock.now)
    return clock


@pytest.fixture(autouse=True)
def caches(monkeypatch: pytest.MonkeyPatch) -> InMemoryCacheService:
    cache = InMemoryCacheService()
    monkeypatch.setattr("app.api.jobs.get_search_cache_store", lambda: cache)
    return cache


@pytest.fixture
async def job_id(client, db_session: AsyncSession) -> UUID:
    job = _job()
    job_id = job.id
    db_session.add(job)
    await db_session.commit()
    return job_id


@pytest.fixture
def job_queries(engine):
    """Every statement that reads ``jobs``, except the version's look at the end of one index."""
    statements: list[str] = []

    def record(_conn, _cursor, statement, *_rest) -> None:
        if "FROM jobs" in statement and not statement.startswith("SELECT max(jobs.last_seen)"):
            statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    yield statements
    event.remove(engine.sync_engine, "before_cursor_execute", record)


@asynccontextmanager
async def _pipeline_process(engine) -> AsyncIterator[None]:
    """What a live pipeline process holds: a lock on a connection of its own."""
    async with engine.connect() as connection:
        await connection.execute(select(func.pg_advisory_lock(PIPELINE_RUN_LOCK_KEY)))
        await connection.commit()
        try:
            yield
        finally:
            await connection.execute(select(func.pg_advisory_unlock(PIPELINE_RUN_LOCK_KEY)))
            await connection.commit()


async def _add_run(db: AsyncSession, status: PipelineRunStatus, *, started: timedelta, ended: timedelta | None) -> None:
    now = datetime.now(timezone.utc)
    db.add(
        PipelineRun(
            status=status, started_at=now - started, completed_at=None if ended is None else now - ended
        )
    )
    await db.commit()


async def _total(client, path: str = SEARCH, **kwargs) -> int:
    response = await client.get(path, **kwargs)
    assert response.status_code == 200, response.text
    return response.json()["total"]


@pytest.mark.parametrize("path", READS)
async def test_a_repeated_read_runs_no_query_for_hours(client, clock, job_id, job_queries, path) -> None:
    first = (await client.get(path)).json()
    assert first and job_queries

    for later in (16 * MINUTE, 2 * HOUR):
        job_queries.clear()
        clock.now = 1_000 + later
        assert (await client.get(path)).json() == first
        assert job_queries == []

    # The limit for changes that leave no trace, such as a cleanup step run by hand.
    clock.now = 1_000 + 3 * HOUR + 1
    await client.get(path)
    assert job_queries


@pytest.mark.parametrize("path", READS)
async def test_a_finished_pipeline_run_makes_the_next_read_fresh(
    client, clock, db_session, job_id, job_queries, path
) -> None:
    await _add_run(db_session, PipelineRunStatus.completed, started=timedelta(days=1), ended=timedelta(hours=20))
    await client.get(path)
    await _add_run(db_session, PipelineRunStatus.completed, started=timedelta(hours=3), ended=timedelta(0))
    job_queries.clear()

    clock.now += catalog_version.CHECK_SECONDS + 1
    await client.get(path)

    assert job_queries


async def test_a_failed_run_changed_jobs_too(client, clock, db_session, job_id) -> None:
    assert await _total(client) == 1
    db_session.add(_job())
    await _add_run(db_session, PipelineRunStatus.failed, started=timedelta(hours=1), ended=timedelta(0))

    clock.now += catalog_version.CHECK_SECONDS + 1

    assert await _total(client) == 2


@pytest.fixture
async def admin_headers(client, db_session: AsyncSession) -> dict[str, str]:
    signed_in = (await oauth_sign_in(client, f"admin_{uuid4().hex[:8]}@example.com")).json()
    db_session.add(Admin(id=uuid4(), user_id=signed_in["user"]["id"], role=AdminRole.super_admin))
    await db_session.commit()
    return {"Authorization": f"Bearer {signed_in['access_token']}"}


_NEW_JOB = {
    "title": "Freshness Analyst",
    "company": "Acme",
    "location": "Berlin",
    "apply_url": "https://example.com/created",
    "description_text": "d",
}


def _bulk(action: str, job_id: UUID) -> tuple[str, str, dict]:
    return "POST", "/admin/jobs/bulk", {"action": action, "job_ids": [str(job_id)]}


# Name: (is the job active before, the request, matches afterwards)
_ADMIN_CHANGES = {
    "deactivate": (True, lambda job_id: ("DELETE", f"/admin/jobs/{job_id}", None), 0),
    "edit to inactive": (True, lambda job_id: ("PATCH", f"/admin/jobs/{job_id}", {"is_active": False}), 0),
    "reactivate": (False, lambda job_id: ("PATCH", f"/admin/jobs/{job_id}", {"is_active": True}), 1),
    "rename": (True, lambda job_id: ("PATCH", f"/admin/jobs/{job_id}", {"title": "Something else"}), 0),
    "create": (True, lambda job_id: ("POST", "/admin/jobs", _NEW_JOB), 2),
    "delete for good": (False, lambda job_id: ("DELETE", f"/admin/jobs/{job_id}/hard", None), 0),
    "bulk deactivate": (True, lambda job_id: _bulk("deactivate", job_id), 0),
    "bulk delete": (True, lambda job_id: _bulk("delete", job_id), 0),
    "bulk activate": (False, lambda job_id: _bulk("activate", job_id), 1),
}


@pytest.mark.parametrize("process", ["backend", "mcp"])
@pytest.mark.parametrize("change", _ADMIN_CHANGES)
async def test_an_admin_change_makes_the_next_search_fresh(
    client, clock, db_session, admin_headers, job_id, job_queries, monkeypatch, change, process
) -> None:
    active, request, matches = _ADMIN_CHANGES[change]
    if not active:
        (await db_session.get(Job, job_id)).is_active = False
        await db_session.commit()
    assert await _total(client) == int(active)
    if process == "mcp":  # another process: nobody tells it, it has to look
        monkeypatch.setattr(catalog_version, "invalidate", lambda: None)

    method, path, body = request(job_id)
    response = await client.request(method, path, headers=admin_headers, json=body)
    assert response.status_code in (200, 201), response.text
    job_queries.clear()
    if process == "mcp":
        clock.now += catalog_version.CHECK_SECONDS + 1

    assert await _total(client) == matches
    assert job_queries


async def test_a_running_pipeline_keeps_the_short_ttl(client, clock, db_session, engine, job_id, job_queries) -> None:
    await _add_run(db_session, PipelineRunStatus.running, started=timedelta(minutes=5), ended=None)
    async with _pipeline_process(engine):
        await client.get(SEARCH)
        job_queries.clear()

        clock.now += 4 * MINUTE
        await client.get(SEARCH)
        assert job_queries == []

        clock.now += 2 * MINUTE
        await client.get(SEARCH)
        assert job_queries


async def test_a_run_that_crashed_does_not_keep_the_short_ttl(client, clock, db_session, job_id, job_queries) -> None:
    """The row says "running" for good, but the process that held the lock is gone."""
    await _add_run(db_session, PipelineRunStatus.running, started=timedelta(minutes=5), ended=None)
    await client.get(SEARCH)
    job_queries.clear()

    clock.now += 2 * HOUR
    await client.get(SEARCH)

    assert job_queries == []


async def test_what_was_cached_before_a_run_is_not_served_after_it(client, clock, db_session, engine, job_id) -> None:
    """``--step ingest`` holds the lock but writes no row, so nothing in the database tells the two apart."""
    assert await _total(client) == 1
    async with _pipeline_process(engine):
        clock.now += catalog_version.CHECK_SECONDS + 1
        assert await _total(client) == 1
        db_session.add(_job())
        await db_session.commit()

    clock.now += catalog_version.CHECK_SECONDS + 1

    assert await _total(client) == 2


async def test_an_ingest_step_nobody_searched_during_is_noticed_afterwards(client, clock, db_session, job_id) -> None:
    """It writes no run row, and its lock is gone again, but the jobs it wrote say when."""
    assert await _total(client) == 1
    db_session.add(_job(last_seen=datetime.now(timezone.utc) + timedelta(minutes=30)))
    await db_session.commit()

    clock.now += catalog_version.CHECK_SECONDS + 1

    assert await _total(client) == 2


async def test_all_pages_cached_together_are_in_the_same_order(client, clock, db_session, monkeypatch) -> None:
    """A page made late in the life of the ranking decision must not outlive it."""
    now = datetime.now(timezone.utc)
    for days in range(6):  # the oldest rank best
        db_session.add(_job(description_text="freshness " * (days + 1), posted_at=now - timedelta(days=days + 1)))
    await db_session.commit()
    path = f"{SEARCH}&page_size=2&page="

    await client.get(f"{path}3")  # decides that this search is ranked
    clock.now += catalog_version.LONG_TTL_SECONDS - 60
    found = (await client.get(f"{path}1")).json()["items"]
    monkeypatch.setattr("app.services.jobs.search.MAX_RANKED_MATCHES", 1)
    clock.now += 2 * HOUR
    found += (await client.get(f"{path}2")).json()["items"] + (await client.get(f"{path}3")).json()["items"]

    assert len({item["id"] for item in found}) == 6


async def test_an_unreadable_version_means_the_short_ttl(client, clock, job_id, job_queries, monkeypatch) -> None:
    async def broken(_session_factory):
        raise OSError("database down")

    monkeypatch.setattr(catalog_version, "_read", broken)
    assert await _total(client) == 1

    job_queries.clear()
    clock.now += 4 * MINUTE
    assert await _total(client) == 1
    assert job_queries == []

    clock.now += 2 * MINUTE
    assert await _total(client) == 1
    assert job_queries


@pytest.mark.parametrize(
    ("posted_within", "still_cached", "expired"),
    [("24h", 14 * MINUTE, 15 * MINUTE), ("7d", 100 * MINUTE, 102 * MINUTE), ("30d", 179 * MINUTE, 181 * MINUTE)],
)
async def test_a_short_window_is_counted_again_sooner(
    client, clock, job_id, job_queries, posted_within, still_cached, expired
) -> None:
    path = f"{SEARCH}&posted_within={posted_within}"
    assert await _total(client, path) == 1

    job_queries.clear()
    clock.now = 1_000 + still_cached
    assert await _total(client, path) == 1
    assert job_queries == []

    clock.now = 1_000 + expired
    assert await _total(client, path) == 1
    assert job_queries


async def test_a_job_leaves_the_last_24_hours_within_minutes(client, clock, db_session, job_id) -> None:
    (await db_session.get(Job, job_id)).posted_at = datetime.now(timezone.utc) - timedelta(hours=23, minutes=59)
    await db_session.commit()
    assert await _total(client, f"{SEARCH}&posted_within=24h") == 1

    # Two minutes later, as the database sees it.
    (await db_session.get(Job, job_id)).posted_at = datetime.now(timezone.utc) - timedelta(hours=24, minutes=1)
    await db_session.commit()
    clock.now += 15 * MINUTE

    assert await _total(client, f"{SEARCH}&posted_within=24h") == 0


async def test_saved_jobs_stay_private_and_are_not_kept(client, clock, db_session, job_id, job_queries) -> None:
    other = _job(title="Freshness Other")
    other_id = other.id
    db_session.add(other)
    await db_session.commit()
    headers = []
    for saved in (job_id, other_id):
        signed_in = (await oauth_sign_in(client, f"saved_{uuid4().hex[:8]}@example.com")).json()
        db_session.add(SavedJob(user_id=signed_in["user"]["id"], job_id=saved))
        await db_session.commit()
        headers.append({"Authorization": f"Bearer {signed_in['access_token']}"})

    path = "/jobs?saved_only=true"
    shown = [(await client.get(path, headers=header)).json()["items"] for header in headers]
    assert [[item["id"] for item in items] for items in shown] == [[str(job_id)], [str(other_id)]]

    # Few people ever read the same entry, and the query is fast.
    job_queries.clear()
    clock.now += 6 * MINUTE
    await client.get(path, headers=headers[0])
    assert job_queries
