"""PostgreSQL row-version regression tests for changed-only ingestion.

Set PIPELINE_TEST_DATABASE_URL to a migrated disposable PostgreSQL database to
run this suite. The tests use an outer transaction and leave no committed rows.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pipeline.domain import JobSchema
from pipeline.domain.job_identity import fingerprint_for
from pipeline.domain.sync_result import SYNC_SOURCES, IngestResult
from pipeline.stages.ingest.upsert import upsert_jobs
from pipeline.repositories import LocationUpdate
from pipeline.repositories.sightings import (
    count_stale_jobs,
    delete_sightings,
    get_previous_successful_source_counts,
    prune_abandoned_sightings,
    prune_expired_pipeline_runs,
)
from pipeline.repositories.sqlalchemy_repo import SQLAlchemyJobRepository
from pipeline.repositories.sync_ops import (
    batched_mark_stale_jobs_inactive,
)
from pipeline.runtime.orchestrator import PipelineRunner
from pipeline.runtime.state import PipelineStateManager


TEST_DATABASE_URL = os.getenv("PIPELINE_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not TEST_DATABASE_URL,
        reason="PIPELINE_TEST_DATABASE_URL is not configured",
    ),
]


@pytest.fixture
async def postgres_session():
    assert TEST_DATABASE_URL is not None
    engine = create_async_engine(TEST_DATABASE_URL)
    async with engine.connect() as connection:
        migrated = await connection.scalar(text("SELECT to_regclass('public.pipeline_job_sightings') IS NOT NULL"))
        await connection.rollback()
        if not migrated:
            await engine.dispose()
            pytest.skip("test database has not been upgraded to the sightings migration")

        transaction = await connection.begin()
        factory = async_sessionmaker(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        async with factory() as session:
            yield session
        await transaction.rollback()
    await engine.dispose()


def _job(
    apply_url: str,
    *,
    description: str,
    title: str = "Database I/O Intern",
    **overrides,
) -> JobSchema:
    values = {
        "source": "greenhouse",
        "title": title,
        "company": "I/O Test",
        "location": "Remote",
        "apply_url": apply_url,
        "description_text": description,
        "job_category": "software_engineering",
    }
    values.update(overrides)
    return JobSchema(**values)


async def _row_version(session, fingerprint: str):
    return (
        await session.execute(
            text(
                """
                SELECT
                    xmin::text,
                    ctid::text,
                    search_vector::text,
                    job_category,
                    description_embedding IS NULL AS embedding_is_null
                FROM jobs
                WHERE fingerprint = :fingerprint
                """
            ),
            {"fingerprint": fingerprint},
        )
    ).one()


@pytest.mark.asyncio
async def test_identical_ingest_preserves_xmin_and_ctid(postgres_session) -> None:
    apply_url = f"https://example.invalid/io-test/{uuid4()}"
    job = _job(
        apply_url,
        description="This description is long enough to produce a stable search vector.",
    )
    fingerprint = fingerprint_for(job)

    first_sync = uuid4()
    inserted = await upsert_jobs(
        postgres_session,
        [job],
        sync_id=first_sync,
        batch_size=10,
    )
    before = await _row_version(postgres_session, fingerprint)

    duplicate_sighting = await upsert_jobs(
        postgres_session,
        [job, job],
        sync_id=first_sync,
        batch_size=10,
    )
    unchanged = await upsert_jobs(
        postgres_session,
        [job],
        sync_id=uuid4(),
        batch_size=10,
    )
    after = await _row_version(postgres_session, fingerprint)
    first_sync_sightings = await postgres_session.scalar(
        text(
            """
            SELECT count(*)
            FROM pipeline_job_sightings
            WHERE sync_id = :sync_id
              AND fingerprint = :fingerprint
            """
        ),
        {"sync_id": first_sync, "fingerprint": fingerprint},
    )

    assert inserted.changed == 1
    assert duplicate_sighting.seen == 1
    assert duplicate_sighting.changed == 0
    assert first_sync_sightings == 1
    assert unchanged.changed == 0
    assert after.xmin == before.xmin
    assert after.ctid == before.ctid
    assert after.search_vector == before.search_vector


@pytest.mark.asyncio
async def test_description_change_creates_one_row_version_and_invalidates_category(
    postgres_session,
) -> None:
    apply_url = f"https://example.invalid/io-test/{uuid4()}"
    original = _job(
        apply_url,
        description="Original database engineering internship description.",
    )
    fingerprint = fingerprint_for(original)
    await upsert_jobs(postgres_session, [original], sync_id=uuid4(), batch_size=10)
    await postgres_session.execute(
        text(
            """
            UPDATE jobs
            SET description_embedding = array_fill(0.0::real, ARRAY[1024])::halfvec(1024)
            WHERE fingerprint = :fingerprint
            """
        ),
        {"fingerprint": fingerprint},
    )
    await postgres_session.commit()
    before = await _row_version(postgres_session, fingerprint)
    before_matches_changed_term = await postgres_session.scalar(
        text(
            """
            SELECT search_vector @@ plainto_tsquery('english', 'distributed')
            FROM jobs
            WHERE fingerprint = :fingerprint
            """
        ),
        {"fingerprint": fingerprint},
    )

    changed = _job(
        apply_url,
        description="Changed distributed systems internship description.",
    )
    stats = await upsert_jobs(postgres_session, [changed], sync_id=uuid4(), batch_size=10)
    after = await _row_version(postgres_session, fingerprint)
    after_matches_changed_term = await postgres_session.scalar(
        text(
            """
            SELECT search_vector @@ plainto_tsquery('english', 'distributed')
            FROM jobs
            WHERE fingerprint = :fingerprint
            """
        ),
        {"fingerprint": fingerprint},
    )

    assert stats.changed == 1
    assert (after.xmin, after.ctid) != (before.xmin, before.ctid)
    assert before.embedding_is_null is False
    assert after.embedding_is_null is True
    assert before_matches_changed_term is False
    assert after_matches_changed_term is True
    assert after.search_vector != before.search_vector
    assert after.job_category is None


@pytest.mark.asyncio
async def test_title_change_preserves_embedding_skip_markers_and_invalidates_category(
    postgres_session,
) -> None:
    apply_url = f"https://example.invalid/io-test/{uuid4()}"
    original = _job(
        apply_url,
        description="A stable description whose title will change.",
    )
    fingerprint = fingerprint_for(original)
    await upsert_jobs(postgres_session, [original], sync_id=uuid4(), batch_size=10)
    await postgres_session.execute(
        text(
            """
            UPDATE jobs
            SET embedding_skip_reason = 'too_short',
                embedding_skipped_at = now()
            WHERE fingerprint = :fingerprint
            """
        ),
        {"fingerprint": fingerprint},
    )
    await postgres_session.commit()

    changed = _job(
        apply_url,
        description=original.description_text,
        title="Distributed Database I/O Intern",
    )
    stats = await upsert_jobs(postgres_session, [changed], sync_id=uuid4(), batch_size=10)
    row = (
        await postgres_session.execute(
            text(
                """
                SELECT embedding_skip_reason, embedding_skipped_at, job_category
                FROM jobs
                WHERE fingerprint = :fingerprint
                """
            ),
            {"fingerprint": fingerprint},
        )
    ).one()

    assert stats.changed == 1
    assert row.embedding_skip_reason == "too_short"
    assert row.embedding_skipped_at is not None
    assert row.job_category is None


@pytest.mark.asyncio
async def test_title_change_clears_permanent_embedding_error(postgres_session) -> None:
    apply_url = f"https://example.invalid/io-test/{uuid4()}"
    original = _job(
        apply_url,
        description="A stable description whose embedding the provider rejected.",
    )
    fingerprint = fingerprint_for(original)
    await upsert_jobs(postgres_session, [original], sync_id=uuid4(), batch_size=10)
    await postgres_session.execute(
        text(
            """
            UPDATE jobs
            SET embedding_skip_reason = 'embedding_permanent_error',
                embedding_skipped_at = now()
            WHERE fingerprint = :fingerprint
            """
        ),
        {"fingerprint": fingerprint},
    )
    await postgres_session.commit()

    changed = _job(
        apply_url,
        description=original.description_text,
        title="Renamed Embedding Intern",
    )
    await upsert_jobs(postgres_session, [changed], sync_id=uuid4(), batch_size=10)
    row = (
        await postgres_session.execute(
            text(
                """
                SELECT embedding_skip_reason, embedding_skipped_at
                FROM jobs
                WHERE fingerprint = :fingerprint
                """
            ),
            {"fingerprint": fingerprint},
        )
    ).one()

    assert row.embedding_skip_reason is None
    assert row.embedding_skipped_at is None


@pytest.mark.asyncio
async def test_reactivation_and_nullable_material_field_changes(postgres_session) -> None:
    apply_url = f"https://example.invalid/io-test/{uuid4()}"
    original = _job(
        apply_url,
        title="Database I/O Engineer",  # an intern title would override job_type
        description="A job used to test reactivation and nullable fields.",
        job_type="internship",
    )
    fingerprint = fingerprint_for(original)
    await upsert_jobs(postgres_session, [original], sync_id=uuid4(), batch_size=10)
    await postgres_session.execute(
        text("UPDATE jobs SET is_active = false WHERE fingerprint = :fingerprint"),
        {"fingerprint": fingerprint},
    )
    await postgres_session.commit()

    posted_at = datetime(2026, 6, 29, tzinfo=timezone.utc)
    changed = _job(
        apply_url,
        title=original.title,
        description=original.description_text,
        job_type="full_time",
        posted_at=posted_at,
    )
    changed_stats = await upsert_jobs(
        postgres_session,
        [changed],
        sync_id=uuid4(),
        batch_size=10,
    )
    reactivated = (
        await postgres_session.execute(
            text(
                """
                SELECT is_active, job_type::text, posted_at
                FROM jobs
                WHERE fingerprint = :fingerprint
                """
            ),
            {"fingerprint": fingerprint},
        )
    ).one()

    cleared = _job(
        apply_url,
        title=original.title,
        description=original.description_text,
        job_type=None,
        posted_at=None,
    )
    cleared_stats = await upsert_jobs(
        postgres_session,
        [cleared],
        sync_id=uuid4(),
        batch_size=10,
    )
    cleared_row = (
        await postgres_session.execute(
            text(
                """
                SELECT job_type::text, posted_at
                FROM jobs
                WHERE fingerprint = :fingerprint
                """
            ),
            {"fingerprint": fingerprint},
        )
    ).one()

    assert changed_stats.changed == 1
    assert reactivated.is_active is True
    assert reactivated.job_type == "full_time"
    assert reactivated.posted_at == posted_at
    assert cleared_stats.changed == 1
    assert cleared_row.job_type is None
    assert cleared_row.posted_at is None


@pytest.mark.asyncio
async def test_sightings_sync_preserves_seen_and_manual_jobs_and_marks_stale(
    postgres_session,
) -> None:
    current_sync = uuid4()
    previous_sync = uuid4()
    seen = _job(
        f"https://example.invalid/io-test/{uuid4()}",
        description="A currently observed job description.",
    )
    stale = _job(
        f"https://example.invalid/io-test/{uuid4()}",
        description="A job that disappeared from the source.",
    )
    manual = JobSchema(
        source="manual",
        title="Manual internship",
        company="I/O Test",
        location="Remote",
        apply_url=f"https://example.invalid/io-test/{uuid4()}",
        description_text="A manually managed job that synchronization must preserve.",
    )

    await upsert_jobs(postgres_session, [stale, manual], sync_id=previous_sync, batch_size=10)
    await upsert_jobs(postgres_session, [seen], sync_id=current_sync, batch_size=10)

    stale_before = await count_stale_jobs(postgres_session, current_sync)
    marked = await batched_mark_stale_jobs_inactive(
        postgres_session,
        current_sync,
        batch_size=100,
    )
    states = dict(
        (
            await postgres_session.execute(
                text(
                    """
                    SELECT fingerprint, is_active
                    FROM jobs
                    WHERE fingerprint = ANY(:fingerprints)
                    """
                ),
                {
                    "fingerprints": [
                        fingerprint_for(seen),
                        fingerprint_for(stale),
                        fingerprint_for(manual),
                    ]
                },
            )
        ).all()
    )

    assert stale_before >= 1
    assert marked >= 1
    assert states[fingerprint_for(seen)] is True
    assert states[fingerprint_for(stale)] is False
    assert states[fingerprint_for(manual)] is True

    cleaned = await delete_sightings(postgres_session, current_sync)
    remaining_sightings = await postgres_session.scalar(
        text("SELECT count(*) FROM pipeline_job_sightings WHERE sync_id = :sync_id"),
        {"sync_id": current_sync},
    )
    assert cleaned == 1
    assert remaining_sightings == 0


@pytest.mark.asyncio
async def test_sighting_retention_preserves_resumable_runs_and_skips_unsafe_baselines(
    postgres_session,
) -> None:
    running_sync = uuid4()
    abandoned_sync = uuid4()
    unsafe_run = uuid4()
    safe_run = uuid4()
    safe_counts = {"greenhouse": 90, "lever": 80, "ashby": 70}
    unsafe_results = {
        "source_counts": {"greenhouse": 1, "lever": 1, "ashby": 1},
        "source_complete": {"greenhouse": True, "lever": True, "ashby": True},
        "sync_skipped_reasons": ["test guard"],
    }
    safe_results = {
        "source_counts": safe_counts,
        "source_complete": {"greenhouse": True, "lever": True, "ashby": True},
    }
    await postgres_session.execute(
        text(
            """
            INSERT INTO pipeline_runs (id, status, started_at, completed_at, results)
            VALUES
                (:running_sync, 'running', now() - interval '8 days', NULL, NULL),
                (:unsafe_run, 'completed', now(), now(), :unsafe_results),
                (
                    :safe_run,
                    'completed',
                    now() - interval '1 day',
                    now() - interval '1 day',
                    :safe_results
                )
            """
        ),
        {
            "running_sync": running_sync,
            "unsafe_run": unsafe_run,
            "safe_run": safe_run,
            "unsafe_results": json.dumps(unsafe_results),
            "safe_results": json.dumps(safe_results),
        },
    )
    await postgres_session.execute(
        text(
            """
            INSERT INTO pipeline_job_sightings
                (sync_id, fingerprint, source, created_at)
            VALUES
                (:running_sync, :running_fingerprint, 'greenhouse', now() - interval '8 days'),
                (:abandoned_sync, :abandoned_fingerprint, 'greenhouse', now() - interval '8 days')
            """
        ),
        {
            "running_sync": running_sync,
            "running_fingerprint": str(uuid4()),
            "abandoned_sync": abandoned_sync,
            "abandoned_fingerprint": str(uuid4()),
        },
    )
    await postgres_session.commit()

    baseline = await get_previous_successful_source_counts(
        postgres_session,
        exclude_sync_id=uuid4(),
    )
    pruned = await prune_abandoned_sightings(
        postgres_session,
        retention_days=7,
        batch_size=1,
    )
    remaining_syncs = set(
        (
            await postgres_session.execute(
                text(
                    """
                    SELECT DISTINCT sync_id
                    FROM pipeline_job_sightings
                    WHERE sync_id = ANY(:sync_ids)
                    """
                ),
                {"sync_ids": [running_sync, abandoned_sync]},
            )
        ).scalars()
    )

    assert baseline == {**dict.fromkeys(SYNC_SOURCES, 0), **safe_counts}
    assert pruned == 1
    assert running_sync in remaining_syncs
    assert abandoned_sync not in remaining_syncs


@pytest.mark.asyncio
async def test_prune_expired_pipeline_runs_respects_status_age_and_references(
    postgres_session,
) -> None:
    running_old = uuid4()  # old but running -> preserved
    expired = uuid4()  # old + terminal + unreferenced -> deleted
    recent = uuid4()  # terminal but within retention -> preserved
    referenced = uuid4()  # old + terminal but a sighting references it -> preserved

    await postgres_session.execute(
        text(
            """
            INSERT INTO pipeline_runs (id, status, started_at, completed_at)
            VALUES
                (:running_old, 'running', now() - interval '40 days', NULL),
                (:expired, 'completed', now() - interval '40 days', now() - interval '40 days'),
                (:recent, 'completed', now() - interval '1 day', now() - interval '1 day'),
                (:referenced, 'failed', now() - interval '40 days', now() - interval '40 days')
            """
        ),
        {
            "running_old": running_old,
            "expired": expired,
            "recent": recent,
            "referenced": referenced,
        },
    )
    # A surviving sighting pins the `referenced` run so it is not orphaned.
    await postgres_session.execute(
        text(
            """
            INSERT INTO pipeline_job_sightings (sync_id, fingerprint, source, created_at)
            VALUES (:referenced, :fingerprint, 'greenhouse', now())
            """
        ),
        {"referenced": referenced, "fingerprint": str(uuid4())},
    )
    await postgres_session.commit()

    deleted = await prune_expired_pipeline_runs(
        postgres_session,
        retention_days=30,
        batch_size=1,
    )

    remaining = set(
        (
            await postgres_session.execute(
                text(
                    """
                    SELECT id FROM pipeline_runs
                    WHERE id = ANY(:ids)
                    """
                ),
                {"ids": [running_old, expired, recent, referenced]},
            )
        ).scalars()
    )

    assert deleted == 1
    assert expired not in remaining
    assert running_old in remaining
    assert recent in remaining
    assert referenced in remaining


class _BorrowedSession:
    """Expose one transaction-bound session without allowing helpers to close it."""

    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, _exc_type, _exc, _tb):
        return None

    async def close(self):
        return None

    def __getattr__(self, name):
        return getattr(self._session, name)


def _use_borrowed_session(monkeypatch, session) -> None:
    def factory():
        return _BorrowedSession(session)

    # Patch every module that opens a session on the finalize_sync path so the
    # code under test borrows the fixture's outer-transaction session instead
    # of dialing its own connection.
    for target in (
        "pipeline.runtime.orchestrator.steps.AsyncSessionLocal",
        "pipeline.runtime.orchestrator.sync_safety.AsyncSessionLocal",
        "pipeline.stages.cleanup.batch_updater.AsyncSessionLocal",
    ):
        monkeypatch.setattr(target, factory)


@pytest.mark.asyncio
async def test_incomplete_source_run_performs_no_stale_mutation(
    postgres_session,
    monkeypatch,
) -> None:
    sync_id = uuid4()
    stale = _job(
        f"https://example.invalid/io-test/{uuid4()}",
        description="This job must remain active after an incomplete fetch.",
    )
    seen = _job(
        f"https://example.invalid/io-test/{uuid4()}",
        description="This job was observed during the incomplete fetch.",
    )
    await upsert_jobs(postgres_session, [stale], sync_id=uuid4(), batch_size=10)
    await upsert_jobs(postgres_session, [seen], sync_id=sync_id, batch_size=10)
    ingest = IngestResult(
        sync_id=sync_id,
        total_fetched=1,
        source_counts={**dict.fromkeys(SYNC_SOURCES, 0), "greenhouse": 1},
        fetch_error_counts={**dict.fromkeys(SYNC_SOURCES, 0), "lever": 1},
        source_complete={**dict.fromkeys(SYNC_SOURCES, True), "lever": False},
        jobs_changed=1,
    )
    _use_borrowed_session(monkeypatch, postgres_session)

    marked = await PipelineRunner().finalize_sync(None, ingest)
    stale_active = await postgres_session.scalar(
        text("SELECT is_active FROM jobs WHERE fingerprint = :fingerprint"),
        {"fingerprint": fingerprint_for(stale)},
    )

    assert marked == 0
    assert stale_active is True


@pytest.mark.asyncio
async def test_failed_post_ingest_run_resumes_with_same_sightings(
    postgres_session,
    monkeypatch,
) -> None:
    sync_id = uuid4()
    job = _job(
        f"https://example.invalid/io-test/{uuid4()}",
        description="A sighting retained across a failed post-ingest run.",
    )
    ingest = IngestResult(
        sync_id=sync_id,
        total_fetched=1,
        source_counts={**dict.fromkeys(SYNC_SOURCES, 0), "greenhouse": 1},
        fetch_error_counts=dict.fromkeys(SYNC_SOURCES, 0),
        source_complete=dict.fromkeys(SYNC_SOURCES, True),
        jobs_changed=1,
    )
    await upsert_jobs(postgres_session, [job], sync_id=sync_id, batch_size=10)
    await postgres_session.execute(
        text(
            """
            INSERT INTO pipeline_runs
                (id, status, step_completed, started_at, completed_at, results)
            VALUES
                (:sync_id, 'failed', 'ingest', now(), now(), :results)
            """
        ),
        {
            "sync_id": sync_id,
            "results": json.dumps(ingest.to_metadata()),
        },
    )
    await postgres_session.commit()

    state = PipelineStateManager(run_id=sync_id)
    state._session = postgres_session
    resumed_id = await state.start_run()
    persisted_results = await postgres_session.scalar(
        text("SELECT results FROM pipeline_runs WHERE id = :sync_id"),
        {"sync_id": sync_id},
    )
    resumed = IngestResult.from_metadata(json.loads(persisted_results))
    _use_borrowed_session(monkeypatch, postgres_session)

    assert resumed_id == sync_id
    assert resumed == ingest
    marked = await PipelineRunner().finalize_sync(state, resumed)
    status = await postgres_session.scalar(
        text("SELECT status::text FROM pipeline_runs WHERE id = :sync_id"),
        {"sync_id": sync_id},
    )
    sighting_count = await postgres_session.scalar(
        text("SELECT count(*) FROM pipeline_job_sightings WHERE sync_id = :sync_id"),
        {"sync_id": sync_id},
    )
    job_exists = await postgres_session.scalar(
        text("SELECT count(*) FROM jobs WHERE fingerprint = :fingerprint"),
        {"fingerprint": fingerprint_for(job)},
    )

    assert marked == 0
    assert status == "running"
    assert sighting_count == 0
    assert job_exists == 1


@pytest.mark.asyncio
async def test_location_cleanup_updates_job_and_search_vector_once(
    postgres_session,
) -> None:
    job = _job(
        f"https://example.invalid/io-test/{uuid4()}",
        description="A job used to verify single-source search maintenance.",
    )
    fingerprint = fingerprint_for(job)
    await upsert_jobs(postgres_session, [job], sync_id=uuid4(), batch_size=10)
    before = await _row_version(postgres_session, fingerprint)
    job_id = await postgres_session.scalar(
        text("SELECT id FROM jobs WHERE fingerprint = :fingerprint"),
        {"fingerprint": fingerprint},
    )
    await postgres_session.execute(text("CREATE TEMP TABLE io_job_updates (calls integer)"))
    await postgres_session.execute(
        text(
            """
            CREATE FUNCTION pg_temp.audit_io_job_update()
            RETURNS trigger AS $$
            BEGIN
                INSERT INTO io_job_updates VALUES (1);
                RETURN NEW;
            END;
            $$ LANGUAGE plpgsql
            """
        )
    )
    await postgres_session.execute(
        text(
            """
            CREATE TRIGGER io_job_update_audit
            AFTER UPDATE ON jobs
            FOR EACH ROW EXECUTE FUNCTION pg_temp.audit_io_job_update()
            """
        )
    )
    await postgres_session.commit()

    repo = SQLAlchemyJobRepository(postgres_session)
    updated = await repo.update_job_locations(
        [
            LocationUpdate(
                job_id=job_id,
                city="Denver",
                state="Colorado",
                country="United States",
                is_remote=False,
            )
        ]
    )
    after = await _row_version(postgres_session, fingerprint)
    update_calls = await postgres_session.scalar(text("SELECT count(*) FROM io_job_updates"))

    assert updated == 1
    assert update_calls == 1
    assert after.search_vector != before.search_vector


@pytest.mark.asyncio
async def test_upsert_strips_nul_bytes_from_text_fields(postgres_session) -> None:
    """Regression: NUL bytes in source payloads must not fail the batch upsert.

    PostgreSQL rejects 0x00 in text columns with CharacterNotInRepertoireError;
    the ingest path strips them before the insert.
    """
    apply_url = f"https://example.invalid/io-test/{uuid4()}"
    job = _job(
        apply_url,
        description="This description contains a NUL\x00 byte and is long enough for a vector.",
        title="NUL\x00 Byte Intern",
        company="NUL\x00 Test Co",
        location="Rem\x00ote",
    )
    fingerprint = fingerprint_for(job)

    result = await upsert_jobs(
        postgres_session,
        [job],
        sync_id=uuid4(),
        batch_size=10,
    )

    stored = (
        await postgres_session.execute(
            text(
                """
                SELECT title, company, location, description_text
                FROM jobs
                WHERE fingerprint = :fingerprint
                """
            ),
            {"fingerprint": fingerprint},
        )
    ).one()

    assert result.changed == 1
    assert stored.title == "NUL Byte Intern"
    assert stored.company == "NUL Test Co"
    assert stored.location == "Remote"
    assert "\x00" not in stored.description_text


async def _description_toast_chunk_id(session, fingerprint: str):
    return await session.scalar(
        text("SELECT pg_column_toast_chunk_id(description_text) FROM jobs WHERE fingerprint = :fingerprint"),
        {"fingerprint": fingerprint},
    )


@pytest.mark.asyncio
async def test_non_description_change_keeps_description_toast_value(postgres_session) -> None:
    """A row written for another reason must not rewrite its unchanged description.

    Assigning ``excluded.description_text`` stores a fresh out-of-line copy
    of an identical value; keeping the old datum keeps its TOAST chunk id.
    """
    apply_url = f"https://example.invalid/io-test/{uuid4()}"
    # Random hex compresses poorly, so the value is stored out of line.
    description = " ".join(uuid4().hex for _ in range(600))
    original = _job(apply_url, description=description, posted_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
    fingerprint = fingerprint_for(original)
    await upsert_jobs(postgres_session, [original], sync_id=uuid4(), batch_size=10)
    chunk_before = await _description_toast_chunk_id(postgres_session, fingerprint)
    assert chunk_before is not None, "test description must be TOASTed out of line to be meaningful"

    reposted = _job(apply_url, description=description, posted_at=datetime(2026, 2, 1, tzinfo=timezone.utc))
    stats = await upsert_jobs(postgres_session, [reposted], sync_id=uuid4(), batch_size=10)

    assert stats.changed == 1
    assert dict(stats.change_reasons) == {"posted_at": 1}
    assert await _description_toast_chunk_id(postgres_session, fingerprint) == chunk_before

    rewritten = _job(
        apply_url, description=description + " changed", posted_at=datetime(2026, 2, 1, tzinfo=timezone.utc)
    )
    stats = await upsert_jobs(postgres_session, [rewritten], sync_id=uuid4(), batch_size=10)

    assert dict(stats.change_reasons) == {"description": 1}
    assert await _description_toast_chunk_id(postgres_session, fingerprint) != chunk_before


@pytest.mark.asyncio
async def test_change_reasons_report_inserts_and_reactivations(postgres_session) -> None:
    apply_url = f"https://example.invalid/io-test/{uuid4()}"
    job = _job(apply_url, description="Reactivation reason description for change tracking.")
    fingerprint = fingerprint_for(job)

    inserted = await upsert_jobs(postgres_session, [job], sync_id=uuid4(), batch_size=10)
    await postgres_session.execute(
        text("UPDATE jobs SET is_active = false WHERE fingerprint = :fingerprint"),
        {"fingerprint": fingerprint},
    )
    await postgres_session.commit()
    reactivated = await upsert_jobs(postgres_session, [job], sync_id=uuid4(), batch_size=10)

    assert dict(inserted.change_reasons) == {"inserted": 1}
    assert dict(reactivated.change_reasons) == {"reactivated": 1}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"location": "Berlin, Germany"}, "location"),  # trigger rebuilds NEW.search_vector
        ({"title": "Renamed TOAST Intern"}, "title"),
    ],
)
async def test_trigger_rewrite_keeps_description_toast_value(postgres_session, change, reason) -> None:
    """The pointer must survive the search_vector trigger rewriting NEW."""
    apply_url = f"https://example.invalid/io-test/{uuid4()}"
    description = " ".join(uuid4().hex for _ in range(600))
    original = _job(apply_url, description=description)
    fingerprint = fingerprint_for(original)
    await upsert_jobs(postgres_session, [original], sync_id=uuid4(), batch_size=10)
    chunk_before = await _description_toast_chunk_id(postgres_session, fingerprint)
    assert chunk_before is not None

    # Title is part of the identity fingerprint for some sources; keep the
    # same fingerprint by updating through the same apply_url-keyed job.
    changed = _job(apply_url, description=description, **change)
    if fingerprint_for(changed) != fingerprint:
        pytest.skip(f"{reason} participates in the fingerprint")
    stats = await upsert_jobs(postgres_session, [changed], sync_id=uuid4(), batch_size=10)

    assert stats.change_reasons[reason] == 1
    assert stats.change_reasons["description"] == 0
    assert await _description_toast_chunk_id(postgres_session, fingerprint) == chunk_before


@pytest.mark.asyncio
async def test_reactivation_keeps_description_toast_value(postgres_session) -> None:
    apply_url = f"https://example.invalid/io-test/{uuid4()}"
    description = " ".join(uuid4().hex for _ in range(600))
    job = _job(apply_url, description=description)
    fingerprint = fingerprint_for(job)
    await upsert_jobs(postgres_session, [job], sync_id=uuid4(), batch_size=10)
    chunk_before = await _description_toast_chunk_id(postgres_session, fingerprint)
    await postgres_session.execute(
        text("UPDATE jobs SET is_active = false WHERE fingerprint = :fingerprint"),
        {"fingerprint": fingerprint},
    )
    await postgres_session.commit()

    stats = await upsert_jobs(postgres_session, [job], sync_id=uuid4(), batch_size=10)

    assert dict(stats.change_reasons) == {"reactivated": 1}
    assert await _description_toast_chunk_id(postgres_session, fingerprint) == chunk_before


class _RejectingClassifier:
    def __init__(self) -> None:
        self.seen: list[str] = []

    async def classify_batch_with_reasons(self, inputs):
        self.seen.extend(title for title, _ in inputs)
        return [(None, "no_mappable_token") for _ in inputs]


@pytest.mark.asyncio
async def test_classify_stops_resending_a_rejected_job_until_its_text_changes(postgres_session) -> None:
    from pipeline.runtime.classify_step import run_classify_step

    apply_url = f"https://example.invalid/io-test/{uuid4()}"
    title = f"Unclassifiable {uuid4().hex}"
    job = _job(apply_url, title=title, description="A posting the model cannot map.", job_category=None)
    await upsert_jobs(postgres_session, [job], sync_id=uuid4(), batch_size=10)

    async def failures() -> int:
        return await postgres_session.scalar(
            text("SELECT classification_failures FROM jobs WHERE fingerprint = :fp"), {"fp": fingerprint_for(job)}
        )

    classifier = _RejectingClassifier()
    for _ in range(3):
        await run_classify_step(db=postgres_session, classifier=classifier, commit_batch_size=50, max_attempts=2)

    assert classifier.seen.count(title) == 2
    assert await failures() == 2

    changed = _job(apply_url, title=title, description="A rewritten posting the model cannot map.", job_category=None)
    await upsert_jobs(postgres_session, [changed], sync_id=uuid4(), batch_size=10)
    assert await failures() == 0


async def _location(session, fingerprint: str):
    return (
        await session.execute(
            text("SELECT city, state, country, xmin::text AS xmin FROM jobs WHERE fingerprint = :fingerprint"),
            {"fingerprint": fingerprint},
        )
    ).one()


@pytest.mark.asyncio
async def test_source_location_is_stored_and_replaces_parsed_values(postgres_session) -> None:
    apply_url = f"https://example.invalid/io-test/{uuid4()}"
    plain = _job(apply_url, description="Location test job.", location="Denver, CO")
    fingerprint = fingerprint_for(plain)
    await upsert_jobs(postgres_session, [plain], sync_id=uuid4(), batch_size=10)
    # Cleanup parsed the free text.
    await postgres_session.execute(
        text("UPDATE jobs SET city = 'Denver', state = 'Colorado', country = 'Colombia' WHERE fingerprint = :f"),
        {"f": fingerprint},
    )
    await postgres_session.commit()

    located = _job(
        apply_url,
        description=plain.description_text,
        location="Denver, CO",
        city="Denver",
        state="Colorado",
        country="United States",
    )
    stats = await upsert_jobs(postgres_session, [located], sync_id=uuid4(), batch_size=10)
    stored = await _location(postgres_session, fingerprint)

    assert stats.changed == 1
    assert stats.change_reasons["location_fields"] == 1
    assert (stored.city, stored.state, stored.country) == ("Denver", "Colorado", "United States")

    # The same source location again writes nothing.
    again = await upsert_jobs(postgres_session, [located], sync_id=uuid4(), batch_size=10)
    assert again.changed == 0
    assert (await _location(postgres_session, fingerprint)).xmin == stored.xmin


@pytest.mark.asyncio
async def test_parsed_location_survives_a_source_without_one(postgres_session) -> None:
    apply_url = f"https://example.invalid/io-test/{uuid4()}"
    original = _job(apply_url, description="Location test job.", location="Berlin, Germany")
    fingerprint = fingerprint_for(original)
    await upsert_jobs(postgres_session, [original], sync_id=uuid4(), batch_size=10)
    await postgres_session.execute(
        text("UPDATE jobs SET city = 'Berlin', country = 'Germany' WHERE fingerprint = :f"),
        {"f": fingerprint},
    )
    await postgres_session.commit()

    retitled = _job(apply_url, description=original.description_text, location="Berlin, Germany", title="Renamed")
    await upsert_jobs(postgres_session, [retitled], sync_id=uuid4(), batch_size=10)
    kept = await _location(postgres_session, fingerprint)

    moved = _job(apply_url, description=original.description_text, location="Munich, Germany", title="Renamed")
    await upsert_jobs(postgres_session, [moved], sync_id=uuid4(), batch_size=10)
    cleared = await _location(postgres_session, fingerprint)

    assert (kept.city, kept.state, kept.country) == ("Berlin", None, "Germany")
    # A changed free-text location clears the parsed values for re-parsing.
    assert (cleared.city, cleared.state, cleared.country) == (None, None, None)


@pytest.mark.asyncio
async def test_sql_normalizer_leaves_ats_location_alone(postgres_session) -> None:
    # Ingest and the cleanup SQL normalizer apply the same rules, so values
    # ingest stored are never rewritten (and written back on the next change).
    from pipeline.stages.cleanup.location.source_fields import normalize_source_location
    from pipeline.stages.cleanup.normalizer import _normalize_existing_states

    fields = [
        ("Guwahati", "Assam", "in"),
        ("New York", "NY", "us"),
        ("Delhi", None, "in"),
        ("bangalore", "KA", "in"),
        ("Victoria", "BC", "ca"),
        ("Kent", "WA", "us"),
        ("Lebanon", "NH", "us"),
        ("Ontario", "ON", "ca"),
        ("India", "KA", "in"),
        ("Central Islip", "NY", "us"),
        ("Anyang", None, "kr"),
        ("Singapore", "Singapore", "sg"),
        ("Hesse", "Hessen", "de"),
        ("Washington", "DC", "us"),
        ("Utrecht", "Utrecht", "Nederland"),
    ]
    stored = {}
    for city, state, country in fields:
        normalized = normalize_source_location(city, state, country)
        assert normalized is not None
        job = _job(
            f"https://example.invalid/io-test/{uuid4()}",
            description="Normalizer test job.",
            source="smartrecruiters",
            location=f"{city}, {state}, {country}",
            city=normalized[0],
            state=normalized[1],
            country=normalized[2],
        )
        await upsert_jobs(postgres_session, [job], sync_id=uuid4(), batch_size=10)
        stored[fingerprint_for(job)] = normalized

    await _normalize_existing_states(postgres_session)

    for fingerprint, expected in stored.items():
        row = await _location(postgres_session, fingerprint)
        assert (row.city, row.state, row.country) == expected


async def _store_location(session, location: str, city: str | None, state: str | None, country: str | None) -> str:
    job = _job(
        f"https://example.invalid/io-test/{uuid4()}",
        description="Normalizer test job.",
        location=location,
        city=city,
        state=state,
        country=country,
    )
    await upsert_jobs(session, [job], sync_id=uuid4(), batch_size=10)
    return fingerprint_for(job)


@pytest.mark.asyncio
async def test_sql_normalizer_leaves_parsed_locations_alone(postgres_session) -> None:
    # Same agreement for the free-text parser: what cleanup stores, the next
    # cleanup's SQL pass must not clear.
    from pipeline.stages.cleanup.location_parser import _parse_location_only
    from pipeline.stages.cleanup.normalizer import _normalize_existing_states

    locations = {
        "Surrey, BC": ("Surrey", "British Columbia", "Canada"),
        "Victoria, BC": ("Victoria", "British Columbia", "Canada"),
        "Kent, WA": ("Kent", "Washington", "United States"),
        "Ontario, CA": ("Ontario", "California", "United States"),
        "Lebanon, NH": ("Lebanon", "New Hampshire", "United States"),
        "Peru, IN": ("Peru", "Indiana", "United States"),
        "Greater Manchester, NH": (None, "New Hampshire", "United States"),
        "Lebanon, Goa": ("Lebanon", "Goa", "India"),
        "Italy, Lombardy": (None, "Lombardy", "Italy"),
        "Melbourne, Victoria, Australia": ("Melbourne", "Victoria", "Australia"),
        "Central Islip, NY": ("Central Islip", "New York", "United States"),
        "Central London, UK": (None, None, "United Kingdom"),
        "Greater Noida, India": ("Greater Noida", None, "India"),
        "Greater Boston, MA": (None, "Massachusetts", "United States"),
        "Anyang, South Korea": ("Anyang", None, "South Korea"),
        "Singapore": ("Singapore", None, "Singapore"),
        "Singapore; London": ("Singapore", None, "Singapore"),
        "Singapore, Singapore": ("Singapore", None, "Singapore"),
        "Anywhere, US": (None, None, "United States"),
    }
    stored = {}
    for location, expected in locations.items():
        parsed = _parse_location_only(location)
        assert (parsed["city"], parsed["state"], parsed["country"]) == expected
        stored[await _store_location(postgres_session, location, *expected)] = expected

    await _normalize_existing_states(postgres_session)

    for fingerprint, expected in stored.items():
        row = await _location(postgres_session, fingerprint)
        assert (row.city, row.state, row.country) == expected


@pytest.mark.asyncio
async def test_sql_normalizer_clears_cities_that_are_only_a_region(postgres_session) -> None:
    from pipeline.stages.cleanup.normalizer import _normalize_existing_states

    cleared = [
        ("Ontario", None, "Canada"),
        ("ontario", "Ontario", "Canada"),
        ("Peru", None, "Peru"),
        ("Italy", "Lombardy", "Italy"),
        ("Queensland", "QLD", "Australia"),
        ("Texas", "Us-Tx", "United States"),
        ("Asia", "California", "United States"),
        ("Lombardy", "Lombardia", "Italy"),
        # The state is itself a country, so it is cleared first and leaves none.
        ("Kent", "United Kingdom", None),
        ("Central London", None, "United Kingdom"),
        ("Greater Boston", "Massachusetts", "United States"),
        ("Any City", "California", "United States"),
        ("Anywhere", None, "United States"),
    ]
    kept = [("New York", None, "United States"), ("Washington", "Washington", "United States")]
    stored = {
        await _store_location(postgres_session, "Somewhere", *fields): fields for fields in [*cleared, *kept]
    }

    await _normalize_existing_states(postgres_session)

    for fingerprint, fields in stored.items():
        city = (await _location(postgres_session, fingerprint)).city
        assert city == (fields[0] if fields in kept else None), fields
