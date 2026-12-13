"""Orphan sweep and board retirement against PostgreSQL.

Set PIPELINE_TEST_DATABASE_URL to a migrated disposable PostgreSQL database
(Alembic head, including 0023_job_board_memberships). Each test runs in an
outer transaction that is rolled back.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pipeline.domain import JobSchema
from pipeline.domain.board_snapshot import build_board_snapshot
from pipeline.domain.job_identity import fingerprint_for
from pipeline.repositories.board_snapshots import persist_bootstrap_snapshot, reconcile_board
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
                "WHERE table_name = 'job_board_memberships' AND column_name = 'pending')"
            )
        )
        await connection.rollback()
        if not migrated:
            await engine.dispose()
            pytest.skip("test database has not been upgraded to 0023_job_board_memberships")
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


async def _add_board(db, slug: str, jobs: list[JobSchema], *, verified_ago: timedelta, pending: bool = False) -> None:
    await db.execute(
        text(
            "INSERT INTO job_board_snapshots (source, company_slug, board_hash, job_count, last_verified_at) "
            "VALUES ('greenhouse', :slug, :hash, :count, :verified)"
        ),
        {"slug": slug, "hash": uuid4().hex, "count": len(jobs), "verified": NOW - verified_ago},
    )
    for job in jobs:
        await db.execute(
            text(
                "INSERT INTO job_board_memberships (source, company_slug, fingerprint, content_hash, pending) "
                "VALUES ('greenhouse', :slug, :fp, 'hash', :pending)"
            ),
            {"slug": slug, "fp": fingerprint_for(job), "pending": pending},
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

    allowed = await sweep_orphaned_jobs(
        session, board_stale_days=14, board_stale_runs=3, max_ratio=0.25, allow_large=True
    )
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
async def test_pending_members_still_count_as_live(session) -> None:
    job = _job("pending")
    await upsert_jobs(session, [job], sync_id=uuid4(), batch_size=10)
    await _add_board(session, "pending-board", [job], verified_ago=timedelta(0), pending=True)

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


async def _members(db, slug: str) -> dict[str, bool]:
    rows = await db.execute(
        text("SELECT fingerprint, pending FROM job_board_memberships WHERE company_slug = :slug"), {"slug": slug}
    )
    return {fingerprint: pending for fingerprint, pending in rows.all()}


@pytest.mark.asyncio
async def test_reconcile_keeps_memberships_in_step_through_two_strikes(session) -> None:
    kept, dropped, shared = _job("kept"), _job("dropped"), _job("shared")
    await reconcile_board(session, "greenhouse", "board-a", build_board_snapshot([kept, dropped, shared]))
    await reconcile_board(session, "greenhouse", "board-b", build_board_snapshot([shared]))
    assert await _members(session, "board-a") == {
        fingerprint_for(kept): False,
        fingerprint_for(dropped): False,
        fingerprint_for(shared): False,
    }

    # First miss: kept as a pending member, still active.
    await reconcile_board(session, "greenhouse", "board-a", build_board_snapshot([kept]))
    assert await _members(session, "board-a") == {
        fingerprint_for(kept): False,
        fingerprint_for(dropped): True,
        fingerprint_for(shared): True,
    }
    assert await _active(session, dropped)

    # Second miss: dropped is deactivated, shared survives (board-b lists it),
    # and both leave board-a's membership.
    await reconcile_board(session, "greenhouse", "board-a", build_board_snapshot([kept]))
    assert await _members(session, "board-a") == {fingerprint_for(kept): False}
    assert not await _active(session, dropped)
    assert await _active(session, shared)

    stored_hash = await session.scalar(
        text("SELECT board_hash FROM job_board_snapshots WHERE company_slug = 'board-a'")
    )
    assert stored_hash == build_board_snapshot([kept]).board_hash


@pytest.mark.asyncio
async def test_retired_board_takes_its_memberships_with_it(session) -> None:
    await _world(session)

    await sweep_orphaned_jobs(session, board_stale_days=14, board_stale_runs=3, max_ratio=1.0)

    assert await _members(session, "dead") == {}
    assert len(await _members(session, "alive")) == 2


async def _member_rows(db, slug: str) -> dict[str, tuple[str, bool]]:
    rows = await db.execute(
        text("SELECT fingerprint, content_hash, pending FROM job_board_memberships WHERE company_slug = :slug"),
        {"slug": slug},
    )
    return {fingerprint: (content_hash, pending) for fingerprint, content_hash, pending in rows.all()}


async def _stored_manifest(db, slug: str) -> dict[str, str]:
    return await db.scalar(text("SELECT manifest FROM job_board_snapshots WHERE company_slug = :slug"), {"slug": slug})


@pytest.mark.asyncio
async def test_bootstrap_rerun_then_reconcile_diffs_against_existing_members(session) -> None:
    a, b, c = _job("boot-a"), _job("boot-b"), _job("boot-c")
    await upsert_jobs(session, [a, b, c], sync_id=uuid4(), batch_size=10)

    await persist_bootstrap_snapshot(session, "greenhouse", "boot", build_board_snapshot([a, b]))
    await persist_bootstrap_snapshot(session, "greenhouse", "boot", build_board_snapshot([b, c]))
    assert set(await _members(session, "boot")) == {fingerprint_for(b), fingerprint_for(c)}

    snapshot = build_board_snapshot([c])
    await reconcile_board(session, "greenhouse", "boot", snapshot)
    assert await _members(session, "boot") == {fingerprint_for(b): True, fingerprint_for(c): False}
    # The rollback-compatibility manifest always matches the membership rows.
    assert await _stored_manifest(session, "boot") == {
        fingerprint_for(b): "pending:" + build_board_snapshot([b]).manifest[fingerprint_for(b)],
        fingerprint_for(c): snapshot.manifest[fingerprint_for(c)],
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("new_title", [None, "Sweep Intern returns retitled"])
async def test_pending_member_that_reappears_is_live_again(session, new_title) -> None:
    stays, flaky = _job("stays"), _job("flaky")
    await reconcile_board(session, "greenhouse", "flaky-board", build_board_snapshot([stays, flaky]))
    await reconcile_board(session, "greenhouse", "flaky-board", build_board_snapshot([stays]))
    assert (await _member_rows(session, "flaky-board"))[fingerprint_for(flaky)][1] is True

    back = flaky if new_title is None else flaky.model_copy(update={"title": new_title})
    snapshot = build_board_snapshot([stays, back])
    await reconcile_board(session, "greenhouse", "flaky-board", snapshot)

    assert (await _member_rows(session, "flaky-board"))[fingerprint_for(back)] == (
        snapshot.manifest[fingerprint_for(back)],
        False,
    )
    assert await _active(session, back)


@pytest.mark.asyncio
async def test_board_that_drops_to_zero_empties_over_two_strikes_and_keeps_its_row(session) -> None:
    gone = _job("zero")
    await reconcile_board(session, "greenhouse", "zero-board", build_board_snapshot([gone]))

    empty = build_board_snapshot([])
    await reconcile_board(session, "greenhouse", "zero-board", empty, verified=False)
    assert await _members(session, "zero-board") == {fingerprint_for(gone): True}
    assert await _active(session, gone)

    await reconcile_board(session, "greenhouse", "zero-board", empty, verified=False)
    assert await _members(session, "zero-board") == {}
    assert not await _active(session, gone)
    row = (
        await session.execute(
            text("SELECT job_count, board_hash FROM job_board_snapshots WHERE company_slug = 'zero-board'")
        )
    ).one()
    assert row.job_count == 0
    assert row.board_hash == empty.board_hash
    assert await _stored_manifest(session, "zero-board") == {}
