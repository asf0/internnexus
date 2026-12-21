"""Settled-board refresh cadence and board retirement over many runs, against PostgreSQL.

Drives the real ingest, reconcile, pruning and orphan sweep with a fake Workable
client. Time passes by ageing the stored timestamps between runs, so the code
under test keeps using the real clock.

Set PIPELINE_TEST_DATABASE_URL to a migrated disposable PostgreSQL database.
Each test runs in an outer transaction that is rolled back.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pipeline.domain import JobSchema
from pipeline.domain.sync_result import IngestResult
from pipeline.runtime.orchestrator import PipelineRunner, sync_safety
from pipeline.stages.ingest import fetch_all

TEST_DATABASE_URL = os.getenv("PIPELINE_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not TEST_DATABASE_URL, reason="PIPELINE_TEST_DATABASE_URL is not configured"),
]

LISTED = [f"listed-{n}" for n in range(40)]
EMPTY = [f"empty-{n}" for n in range(20)]


@pytest.fixture
async def session():
    assert TEST_DATABASE_URL is not None
    engine = create_async_engine(TEST_DATABASE_URL)
    async with engine.connect() as connection:
        transaction = await connection.begin()
        await connection.execute(text("DELETE FROM job_board_snapshots"))
        await connection.execute(text("UPDATE jobs SET is_active = false WHERE is_active"))
        await connection.execute(text("UPDATE pipeline_runs SET status = 'failed' WHERE status = 'completed'"))
        factory = async_sessionmaker(bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint")
        async with factory() as db:
            yield db
        await transaction.rollback()
    await engine.dispose()


def _posting(slug: str) -> JobSchema:
    return JobSchema(
        source="workable",
        title=f"Cadence Intern {slug}",
        company=slug,
        location="Remote",
        apply_url=f"https://example.invalid/cadence/{slug}",
        description_text="A description long enough for a job posting in the cadence test.",
    )


class _Pipeline:
    """Runs ingest and the sweep repeatedly, ``days`` apart, and records what was requested."""

    def __init__(self, session) -> None:
        self.session = session
        self.boards: dict[str, list[JobSchema]] = {slug: [_posting(slug)] for slug in LISTED}
        self.boards |= {slug: [] for slug in EMPTY}
        self.failing: set[str] = set()
        self.day = 0
        self.requested: dict[int, set[str]] = {}

    def fetch_jobs(self, slug: str) -> list[JobSchema]:
        self.requested[self.day].add(slug)
        if slug in self.failing:
            raise ValueError("broken payload")
        return list(self.boards[slug])

    def close(self) -> None:
        return None

    async def run(self) -> IngestResult:
        run_id = uuid4()
        self.requested[self.day] = set()
        await self.session.execute(
            text("INSERT INTO pipeline_runs (id, status, started_at) VALUES (:id, 'running', :now)"),
            {"id": run_id, "now": datetime.now(timezone.utc)},
        )
        await self.session.commit()
        runner = PipelineRunner()
        ingest = await fetch_all.fetch_and_ingest_streamed(
            self.session,
            chunk_size=10,
            upsert_batch_size=100,
            api_fetch_concurrency=2,
            not_found_cooldown_hours=24,
            sync_id=run_id,
        )
        await runner.finalize_sync(None, ingest)
        sweep = await runner.sweep_orphans(None)
        assert sweep.skipped_reason is None
        await self.session.execute(
            text("UPDATE pipeline_runs SET status = 'completed', completed_at = :now WHERE id = :id"),
            {"id": run_id, "now": datetime.now(timezone.utc)},
        )
        await self.session.commit()
        return ingest

    async def wait(self, days: int) -> None:
        self.day += days
        shift = {"days": days}
        for statement in (
            "UPDATE job_board_snapshots SET last_verified_at = last_verified_at - make_interval(days => :days), "
            "changed_at = changed_at - make_interval(days => :days)",
            "UPDATE pipeline_runs SET started_at = started_at - make_interval(days => :days), "
            "completed_at = completed_at - make_interval(days => :days)",
        ):
            await self.session.execute(text(statement), shift)
        await self.session.commit()

    async def active(self) -> set[str]:
        rows = await self.session.execute(text("SELECT company FROM jobs WHERE is_active AND source = 'workable'"))
        return set(rows.scalars())


@pytest.fixture
def pipeline(session, monkeypatch, tmp_path) -> _Pipeline:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    driver = _Pipeline(session)

    class _SessionCtx:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *_exc):
            return None

    async def _bootstrapped(_db) -> bool:
        return True

    monkeypatch.setattr(sync_safety, "AsyncSessionLocal", _SessionCtx)
    monkeypatch.setattr(sync_safety, "is_bootstrap_complete", _bootstrapped)
    monkeypatch.setattr(fetch_all, "is_bootstrap_complete", _bootstrapped)
    monkeypatch.setattr(fetch_all, "WorkableClient", lambda: driver)
    for name in ("get_greenhouse_slugs", "get_lever_slugs", "get_lever_eu_slugs", "get_ashby_slugs"):
        monkeypatch.setattr(fetch_all, name, lambda: [])
    monkeypatch.setattr(
        fetch_all, "get_roster_slugs", lambda source: list(driver.boards) if source == "workable" else []
    )
    return driver


@pytest.mark.asyncio
@pytest.mark.parametrize("interval_days", [1, 2, 5, 7, 14])
async def test_every_settled_board_is_fetched_and_an_emptied_one_is_retired(pipeline, interval_days) -> None:
    emptied = LISTED[0]
    await pipeline.run()
    assert await pipeline.active() == set(LISTED)

    pipeline.boards[emptied] = []
    retired_on = None
    while pipeline.day < 70:
        await pipeline.wait(interval_days)
        await pipeline.run()
        if retired_on is None and emptied not in await pipeline.active():
            retired_on = pipeline.day
        # Healthy boards stay up throughout, however long they were skipped.
        assert set(LISTED) - {emptied} <= await pipeline.active()

    assert retired_on is not None, "an emptied board was never retired"
    assert retired_on <= 56

    # No board goes longer without a request than the first run at or after its 10-day refresh.
    longest_gap = -(-10 // interval_days) * interval_days
    for slug in (*LISTED[1:], *EMPTY):
        days = [day for day, requested in pipeline.requested.items() if slug in requested]
        gaps = [later - earlier for earlier, later in zip(days, [*days[1:], pipeline.day])]
        assert max(gaps) <= longest_gap, slug


@pytest.mark.asyncio
async def test_one_failed_fetch_after_skips_and_a_long_gap_does_not_retire_a_board(pipeline) -> None:
    """Runs that skipped a board are not runs it failed: they must not use up ``sync.board_stale_runs``."""
    await pipeline.run()
    for _ in range(4):
        await pipeline.wait(1)
        await pipeline.run()
    assert all(not set(LISTED) & pipeline.requested[day] for day in (2, 3, 4))

    await pipeline.wait(16)  # day 20: unverified for 20 days, and absent from the last 3 completed runs
    pipeline.failing = {LISTED[0]}
    await pipeline.run()

    assert LISTED[0] in pipeline.requested[20]
    assert await pipeline.active() == set(LISTED)


@pytest.mark.asyncio
async def test_skipped_boards_do_not_hide_an_outage(pipeline) -> None:
    await pipeline.run()
    await pipeline.wait(1)
    new = [f"new-{n}" for n in range(5)]
    pipeline.boards |= {slug: [] for slug in new}
    pipeline.failing = set(new)

    ingest = await pipeline.run()

    assert ingest.incomplete_board_ratio == 1.0  # not 5 of the 65 boards on the roster
    assert pipeline.requested[1] == set(new)
    restored = IngestResult.from_metadata(ingest.to_metadata())
    assert restored is not None and restored.incomplete_board_ratio == 1.0
