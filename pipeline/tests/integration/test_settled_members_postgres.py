"""Settled board members (used to skip unchanged SmartRecruiters postings) against PostgreSQL.

Set PIPELINE_TEST_DATABASE_URL to a migrated disposable PostgreSQL database
(Alembic head, including 0023_job_board_memberships). Each test runs in an
outer transaction that is rolled back.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pipeline.domain import JobSchema
from pipeline.domain.job_identity import fingerprint_for
from pipeline.repositories.board_snapshots import iter_settled_member_jobs, load_settled_board_entries
from pipeline.stages.ingest.upsert import upsert_jobs

TEST_DATABASE_URL = os.getenv("PIPELINE_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not TEST_DATABASE_URL, reason="PIPELINE_TEST_DATABASE_URL is not configured"),
]

RELEASED = datetime(2026, 5, 16, 22, 8, 22, 310000, tzinfo=timezone.utc)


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
        await connection.execute(text("DELETE FROM job_board_snapshots"))
        factory = async_sessionmaker(bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint")
        async with factory() as db:
            yield db
        await transaction.rollback()
    await engine.dispose()


def _job(posting_id: str) -> JobSchema:
    return JobSchema(
        source="smartrecruiters",
        title=f"Settled Intern {posting_id}",
        company="Acme",
        location="Remote",
        apply_url=f"https://jobs.smartrecruiters.com/Acme/{posting_id}-intern-{uuid4().hex[:8]}",
        description_text="A description long enough for a job posting in the settled-members test.",
        posted_at=RELEASED,
    )


async def _board(db, source: str, slug: str, members: list[tuple[JobSchema, str, bool]]) -> None:
    await db.execute(
        text(
            "INSERT INTO job_board_snapshots (source, company_slug, board_hash, job_count, last_verified_at) "
            "VALUES (CAST(:source AS job_source), :slug, :hash, :count, now())"
        ),
        {"source": source, "slug": slug, "hash": uuid4().hex, "count": len(members)},
    )
    for job, content_hash, pending in members:
        await db.execute(
            text(
                "INSERT INTO job_board_memberships (source, company_slug, fingerprint, content_hash, pending) "
                "VALUES (CAST(:source AS job_source), :slug, :fp, :hash, :pending)"
            ),
            {"source": source, "slug": slug, "fp": fingerprint_for(job), "hash": content_hash, "pending": pending},
        )
    await db.commit()


@pytest.mark.asyncio
async def test_only_settled_members_are_listed(session) -> None:
    settled, pending, carried, other_board, other_source = (_job(n) for n in ("101", "102", "103", "104", "105"))
    await upsert_jobs(session, [settled, pending, carried, other_board, other_source], sync_id=uuid4(), batch_size=10)
    await session.commit()
    plain_hash = "c" * 64  # a plain sha256 hex digest can start with "c"
    await _board(
        session,
        "smartrecruiters",
        "Acme",
        [(settled, plain_hash, False), (pending, "a" * 64, True), (carried, "c2:" + "b" * 64, False)],
    )
    await _board(session, "smartrecruiters", "Other", [(other_board, "d" * 64, False)])
    await _board(session, "greenhouse", "Acme", [(other_source, "e" * 64, False)])

    entries = await load_settled_board_entries(session, "smartrecruiters", "Acme")
    assert entries == [(fingerprint_for(settled), plain_hash, settled.apply_url)]

    rows = [row async for row in iter_settled_member_jobs(session, "smartrecruiters")]
    assert sorted(rows) == sorted(
        [
            ("Acme", settled.apply_url, RELEASED, settled.title),
            ("Other", other_board.apply_url, RELEASED, other_board.title),
        ]
    )


@pytest.mark.asyncio
async def test_board_with_skipped_postings_reconciles_as_unchanged(session) -> None:
    """End to end: stored jobs -> known signatures -> skipped details -> zero-write reconcile."""
    from pipeline.domain.board_snapshot import build_board_snapshot
    from pipeline.repositories.board_snapshots import load_manifest, reconcile_board
    from pipeline.stages.ingest.board_processing import IngestTotals, process_ingest_board, with_source_location
    from pipeline.stages.ingest.source_stream import BoardFetchResult
    from pipeline.stages.ingest.sources.smartrecruiters import posting_id_from_apply_url, posting_signature

    jobs = [_job(n) for n in ("201", "202", "203")]
    await reconcile_board(
        session, "smartrecruiters", "Acme", build_board_snapshot(with_source_location(job) for job in jobs)
    )
    stored = await load_manifest(session, "smartrecruiters", "Acme")

    # What the client would match a listing against.
    known = {
        posting_signature(slug, posting_id_from_apply_url(url) or "", posted_at, title)
        async for slug, url, posted_at, title in iter_settled_member_jobs(session, "smartrecruiters")
    }
    for job in jobs:
        posting_id = posting_id_from_apply_url(job.apply_url) or ""
        assert posting_signature("Acme", posting_id, RELEASED, f"  {job.title}") in known

    totals = IngestTotals()
    board = BoardFetchResult(
        "smartrecruiters", "Acme", [jobs[0]], unchanged_posting_ids=frozenset({"202", "203"})
    )
    listed = await process_ingest_board(
        session,
        board,
        bootstrap=False,
        sync_id=uuid4(),
        upsert_batch_size=10,
        suspicious_drop_ratio=0.5,
        suspicious_drop_min_count=20,
        totals=totals,
    )

    assert listed == 3
    assert (totals.boards_unchanged, totals.boards_changed, totals.total_changed) == (1, 0, 0)
    assert await load_manifest(session, "smartrecruiters", "Acme") == stored



@pytest.mark.asyncio
async def test_detail_outage_keeps_listed_postings_and_still_retires_closed_ones(session) -> None:
    """Every detail request failing run after run keeps listed postings; closed ones still go."""
    from pipeline.domain.board_snapshot import build_board_snapshot
    from pipeline.repositories.board_snapshots import reconcile_board
    from pipeline.stages.ingest.board_processing import IngestTotals, process_ingest_board, with_source_location
    from pipeline.stages.ingest.source_stream import BoardFetchResult

    jobs = {n: _job(n) for n in ("301", "302", "303", "304", "305")}
    await reconcile_board(
        session, "smartrecruiters", "Acme", build_board_snapshot(with_source_location(job) for job in jobs.values())
    )

    for _run in range(6):
        # 301 and 302 are due for a refresh and their details fail; 303 and 304
        # are skipped as unchanged; 305 has closed and is no longer listed.
        board = BoardFetchResult(
            "smartrecruiters",
            "Acme",
            [],
            partial=True,
            unchanged_posting_ids=frozenset({"303", "304"}),
            failed_posting_ids=frozenset({"301", "302"}),
        )
        await process_ingest_board(
            session,
            board,
            bootstrap=False,
            sync_id=uuid4(),
            upsert_batch_size=10,
            suspicious_drop_ratio=0.5,
            suspicious_drop_min_count=20,
            totals=IngestTotals(),
        )

    rows = await session.execute(
        text("SELECT fingerprint, is_active FROM jobs WHERE fingerprint = ANY(:fps)"),
        {"fps": [fingerprint_for(job) for job in jobs.values()]},
    )
    active = {fingerprint: is_active for fingerprint, is_active in rows.all()}
    assert {n: active[fingerprint_for(job)] for n, job in jobs.items()} == {
        "301": True,
        "302": True,
        "303": True,
        "304": True,
        "305": False,
    }
