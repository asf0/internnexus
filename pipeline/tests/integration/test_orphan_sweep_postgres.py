"""Orphan sweep and board retirement against PostgreSQL.

Set PIPELINE_TEST_DATABASE_URL to a migrated disposable PostgreSQL database
(Alembic head, including 0020_board_last_verified_at). Each test runs in an
outer transaction that is rolled back.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pipeline.domain import JobSchema
from pipeline.domain.board_snapshot import build_board_snapshot
from pipeline.domain.job_identity import fingerprint_for
from pipeline.repositories.board_snapshots import reconcile_board
from pipeline.repositories.orphan_sweep import sweep_orphaned_jobs
from pipeline.stages.ingest.upsert import upsert_jobs

TEST_DATABASE_URL = os.getenv("PIPELINE_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not TEST_DATABASE_URL, reason="PIPELINE_TEST_DATABASE_URL is not configured"),
]

NOW = datetime.now(timezone.utc)


@pytest.fixture
async def session():
    assert TEST_DATABASE_URL is not None
    engine = create_async_engine(TEST_DATABASE_URL)
    async with engine.connect() as connection:
        migrated = await connection.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
                "WHERE table_name = 'job_board_snapshots' AND column_name = 'last_verified_at')"
            )
        )
        await connection.rollback()
        if not migrated:
            await engine.dispose()
            pytest.skip("test database has not been upgraded to 0020_board_last_verified_at")
        transaction = await connection.begin()
        # Isolate from rows other suites may have committed.
        await connection.execute(text("DELETE FROM job_board_snapshots"))
        await connection.execute(text("UPDATE jobs SET is_active = false WHERE is_active"))
        await connection.execute(text("UPDATE pipeline_runs SET status = 'failed' WHERE status = 'completed'"))
        factory = async_sessionmaker(bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint")
        async with factory() as db:
            yield db
        await transaction.rollback()
    await engine.dispose()


def _job(slug: str) -> JobSchema:
    return JobSchema(
        source="greenhouse",
        title=f"Sweep Intern {slug}",
        company="Sweep Test",
        location="Remote",
        apply_url=f"https://example.invalid/sweep/{slug}/{uuid4()}",
        description_text="A description long enough for a job posting in the sweep test.",
    )


async def _add_board(db, slug: str, jobs: list[JobSchema], *, verified_ago: timedelta) -> None:
    manifest = {fingerprint_for(job): "hash" for job in jobs}
    await db.execute(
        text(
            "INSERT INTO job_board_snapshots (source, company_slug, board_hash, manifest, job_count, last_verified_at) "
            "VALUES ('greenhouse', :slug, :hash, CAST(:manifest AS jsonb), :count, :verified)"
        ),
        {
            "slug": slug,
            "hash": uuid4().hex,
            "manifest": json.dumps(manifest),
            "count": len(manifest),
            "verified": NOW - verified_ago,
        },
    )
    await db.commit()


async def _completed_runs(db, *days_ago: float) -> None:
    for ago in days_ago:
        await db.execute(
            text(
                "INSERT INTO pipeline_runs (id, status, started_at, completed_at) "
                "VALUES (:id, 'completed', :started, :started)"
            ),
            {"id": uuid4(), "started": NOW - timedelta(days=ago)},
        )
    await db.commit()


async def _active(db, job: JobSchema) -> bool:
    return bool(
        await db.scalar(text("SELECT is_active FROM jobs WHERE fingerprint = :fp"), {"fp": fingerprint_for(job)})
    )


async def _world(db):
    live, stale_only, shared, orphan, manual = (_job(n) for n in ("live", "stale", "shared", "orphan", "manual"))
    await upsert_jobs(db, [live, stale_only, shared, orphan, manual], sync_id=uuid4(), batch_size=10)
    await db.execute(text("UPDATE jobs SET source = 'manual' WHERE fingerprint = :fp"), {"fp": fingerprint_for(manual)})
    await db.commit()
    await _add_board(db, "alive", [live, shared], verified_ago=timedelta(hours=1))
    await _add_board(db, "dead", [stale_only, shared], verified_ago=timedelta(days=30))
    await _completed_runs(db, 1, 2, 3)  # "dead" missed the last three runs
    return live, stale_only, shared, orphan, manual


@pytest.mark.asyncio
async def test_sweep_retires_stale_boards_and_deactivates_orphans(session) -> None:
    live, stale_only, shared, orphan, manual = await _world(session)

    result = await sweep_orphaned_jobs(session, board_stale_days=14, board_stale_runs=3, max_ratio=1.0, batch_size=1)

    assert (result.active_jobs, result.orphans_found, result.stale_boards) == (4, 2, 1)
    assert result.boards_retired == 1
    assert result.jobs_deactivated == 2
    assert await _active(session, live)
    assert await _active(session, shared)  # still listed by a live board
    assert not await _active(session, stale_only)
    assert not await _active(session, orphan)
    assert await _active(session, manual)  # manual jobs are never swept
    slugs = (await session.execute(text("SELECT company_slug FROM job_board_snapshots"))).scalars().all()
    assert slugs == ["alive"]


@pytest.mark.asyncio
async def test_large_sweep_is_refused_without_permission(session) -> None:
    live, stale_only, shared, orphan, manual = await _world(session)

    result = await sweep_orphaned_jobs(session, board_stale_days=14, board_stale_runs=3, max_ratio=0.25)

    assert result.orphans_found == 2
    assert result.jobs_deactivated == 0
    assert result.skipped_reason and "--allow-large-sweep" in result.skipped_reason
    assert await _active(session, orphan) and await _active(session, stale_only)
    assert await session.scalar(text("SELECT count(*) FROM job_board_snapshots")) == 2

    allowed = await sweep_orphaned_jobs(session, board_stale_days=14, board_stale_runs=3, max_ratio=0.25, allow_large=True)
    assert allowed.jobs_deactivated == 2


@pytest.mark.asyncio
async def test_dry_run_writes_nothing(session) -> None:
    _live, stale_only, _shared, orphan, _manual = await _world(session)

    result = await sweep_orphaned_jobs(session, board_stale_days=14, board_stale_runs=3, max_ratio=1.0, dry_run=True)

    assert result.skipped_reason == "dry_run"
    assert await _active(session, orphan) and await _active(session, stale_only)
    assert await session.scalar(text("SELECT count(*) FROM job_board_snapshots")) == 2


@pytest.mark.asyncio
async def test_swept_job_is_reactivated_when_its_board_returns(session) -> None:
    _live, stale_only, _shared, _orphan, _manual = await _world(session)
    await sweep_orphaned_jobs(session, board_stale_days=14, board_stale_runs=3, max_ratio=1.0)
    assert not await _active(session, stale_only)

    # The dead board comes back with the same posting: no snapshot exists any
    # more, so the posting is "changed" and the upsert reactivates it.
    await reconcile_board(session, "greenhouse", "dead", build_board_snapshot([stale_only]))

    assert await _active(session, stale_only)
    verified = await session.scalar(
        text("SELECT last_verified_at FROM job_board_snapshots WHERE company_slug = 'dead'")
    )
    assert verified > NOW - timedelta(minutes=5)


@pytest.mark.asyncio
async def test_pending_manifest_entries_still_count_as_live(session) -> None:
    job = _job("pending")
    await upsert_jobs(session, [job], sync_id=uuid4(), batch_size=10)
    await session.execute(
        text(
            "INSERT INTO job_board_snapshots (source, company_slug, board_hash, manifest, job_count) "
            "VALUES ('greenhouse', 'pending-board', 'h', CAST(:manifest AS jsonb), 0)"
        ),
        {"manifest": json.dumps({fingerprint_for(job): "pending:hash"})},
    )
    await session.commit()

    result = await sweep_orphaned_jobs(session, board_stale_days=14, board_stale_runs=3, max_ratio=1.0)

    assert result.orphans_found == 0
    assert await _active(session, job)



@pytest.mark.asyncio
async def test_board_is_not_stale_after_a_long_gap_between_runs(session) -> None:
    """Manual runs: a board verified by the last run is not retired just because that run was weeks ago."""
    job = _job("gap")
    await upsert_jobs(session, [job], sync_id=uuid4(), batch_size=10)
    await _add_board(session, "gap-board", [job], verified_ago=timedelta(days=20))
    await _completed_runs(session, 20, 21, 22)

    result = await sweep_orphaned_jobs(session, board_stale_days=14, board_stale_runs=3, max_ratio=1.0)

    assert result.stale_boards == 0
    assert result.orphans_found == 0
    assert await _active(session, job)


@pytest.mark.asyncio
async def test_nothing_is_stale_without_enough_completed_runs(session) -> None:
    job = _job("young")
    await upsert_jobs(session, [job], sync_id=uuid4(), batch_size=10)
    await _add_board(session, "old-board", [job], verified_ago=timedelta(days=60))
    await _completed_runs(session, 1, 2)  # only two runs on record

    result = await sweep_orphaned_jobs(session, board_stale_days=14, board_stale_runs=3, max_ratio=1.0)

    assert result.stale_boards == 0
    assert await _active(session, job)


@pytest.mark.asyncio
async def test_refusal_reports_orphans_by_source(session) -> None:
    await _world(session)

    result = await sweep_orphaned_jobs(session, board_stale_days=14, board_stale_runs=3, max_ratio=0.01)

    assert result.skipped_reason is not None
    assert result.orphans_by_source == {"greenhouse": 2}


@pytest.mark.asyncio
async def test_guard_boundary_allows_exactly_the_limit(session) -> None:
    await _world(session)  # 4 active non-manual jobs, 2 orphans

    at_limit = await sweep_orphaned_jobs(session, board_stale_days=14, board_stale_runs=3, max_ratio=0.5, dry_run=True)
    assert at_limit.skipped_reason == "dry_run"  # 2 <= int(4 * 0.5): allowed

    over = await sweep_orphaned_jobs(session, board_stale_days=14, board_stale_runs=3, max_ratio=0.49, dry_run=True)
    assert over.skipped_reason and "allow-large-sweep" in over.skipped_reason
