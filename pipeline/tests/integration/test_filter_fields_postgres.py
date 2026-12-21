"""Admin take-downs surviving ingest, and the job-type / work-mode fill, on PostgreSQL.

Set PIPELINE_TEST_DATABASE_URL to a migrated disposable database. Everything runs
in an outer transaction and leaves no committed rows.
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
from pipeline.repositories import board_snapshots
from pipeline.stages.cleanup import cleanup_locations
from pipeline.stages.ingest.upsert import upsert_jobs

TEST_DATABASE_URL = os.getenv("PIPELINE_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not TEST_DATABASE_URL, reason="PIPELINE_TEST_DATABASE_URL is not configured"),
]


@pytest.fixture
async def db():
    assert TEST_DATABASE_URL is not None
    engine = create_async_engine(TEST_DATABASE_URL)
    async with engine.connect() as connection:
        transaction = await connection.begin()
        factory = async_sessionmaker(
            bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )
        async with factory() as session:
            yield session
        await transaction.rollback()
    await engine.dispose()


def _job(title: str = "Platform Engineer", **overrides) -> JobSchema:
    values = {
        "source": "lever",
        "title": title,
        "company": "Fill Test",
        "location": "Berlin",
        "apply_url": f"https://example.invalid/fill/{uuid4()}",
        "description_text": "A description long enough to be a job posting.",
    }
    values.update(overrides)
    return JobSchema(**values)


async def _upsert(db, *jobs: JobSchema):
    return await upsert_jobs(db, list(jobs), sync_id=uuid4(), batch_size=10)


async def _row(db, job: JobSchema):
    result = await db.execute(
        text(
            "SELECT title, is_active, admin_hidden_at, job_type::text, work_mode::text, xmin::text"
            " FROM jobs WHERE fingerprint = :fp"
        ),
        {"fp": fingerprint_for(job)},
    )
    return result.one()


async def _set(db, job: JobSchema, assignments: str) -> None:
    await db.execute(text(f"UPDATE jobs SET {assignments} WHERE fingerprint = :fp"), {"fp": fingerprint_for(job)})
    await db.commit()


async def test_a_job_hidden_by_an_admin_is_not_reactivated_or_rewritten(db) -> None:
    job = _job()
    await _upsert(db, job)
    await _set(db, job, "is_active = false, admin_hidden_at = now()")
    before = await _row(db, job)

    again = await _upsert(db, job)

    after = await _row(db, job)
    assert after.is_active is False
    assert again.changed == 0
    assert after.xmin == before.xmin


async def test_a_hidden_job_takes_content_changes_but_stays_down(db) -> None:
    job = _job()
    await _upsert(db, job)
    await _set(db, job, "is_active = false, admin_hidden_at = now()")

    stats = await _upsert(db, job.model_copy(update={"title": "Senior Platform Engineer"}))

    after = await _row(db, job)
    assert (after.title, after.is_active) == ("Senior Platform Engineer", False)
    assert after.admin_hidden_at is not None
    assert stats.change_reasons == {"title": 1}


async def test_board_reconcile_leaves_a_hidden_job_down(db) -> None:
    job, slug = _job(), f"hidden-{uuid4()}"
    await board_snapshots.reconcile_board(db, "lever", slug, build_board_snapshot([job]))
    await _set(db, job, "is_active = false, admin_hidden_at = now()")

    edited = job.model_copy(update={"description_text": "Another description, also long enough to keep."})
    await board_snapshots.reconcile_board(db, "lever", slug, build_board_snapshot([edited]))

    assert (await _row(db, job)).is_active is False


async def test_a_job_the_pipeline_retired_still_comes_back(db) -> None:
    job = _job()
    await _upsert(db, job)
    await _set(db, job, "is_active = false")

    stats = await _upsert(db, job)

    assert (await _row(db, job)).is_active is True
    assert stats.change_reasons == {"reactivated": 1}


async def _legacy(db, job: JobSchema, job_type: str | None, work_mode: str | None) -> JobSchema:
    """Store ``job`` with the columns an earlier release would have written."""
    await _upsert(db, job)
    quoted = [f"'{value}'" if value else "NULL" for value in (job_type, work_mode)]
    await _set(db, job, f"job_type = {quoted[0]}, work_mode = {quoted[1]}")
    return job


async def test_full_cleanup_fills_old_rows_and_the_next_upsert_agrees(db) -> None:
    intern = await _legacy(db, _job("Data Intern", job_type="full_time"), "full_time", None)
    remote = await _legacy(db, _job("Engineer (Remote)"), None, None)
    nurse = await _legacy(db, _job("Nurse, Full-time", location="Hybrid, London"), None, None)
    typed = await _legacy(db, _job("Clerk Full-time", job_type="part_time", work_mode="on_site"), "part_time", "on_site")

    await cleanup_locations(session=db, process_all=True, chunk_size=2)

    filled = {}
    for name, job in {"intern": intern, "remote": remote, "nurse": nurse, "typed": typed}.items():
        row = await _row(db, job)
        filled[name] = (row.job_type, row.work_mode)
    assert filled == {
        "intern": ("internship", None),
        "remote": (None, "remote"),
        "nurse": ("full_time", "hybrid"),
        "typed": ("part_time", "on_site"),
    }

    # The source still says what it said: ingest must not flip the rows back,
    # and another cleanup must find nothing to do.
    versions = [(await _row(db, job)).xmin for job in (intern, remote, nurse, typed)]
    assert (await _upsert(db, intern, remote, nurse, typed)).changed == 0
    await cleanup_locations(session=db, process_all=True, chunk_size=2)
    assert [(await _row(db, job)).xmin for job in (intern, remote, nurse, typed)] == versions


async def test_scoped_cleanup_only_touches_rows_seen_since(db) -> None:
    old = await _legacy(db, _job("Old Intern"), None, None)
    new = await _legacy(db, _job("New Intern"), None, None)
    await _set(db, old, "last_seen = now() - interval '10 days'")

    await cleanup_locations(session=db, normalize_since=datetime.now(timezone.utc) - timedelta(days=1))

    assert (await _row(db, old)).job_type is None
    assert (await _row(db, new)).job_type == "internship"


async def test_an_interrupted_fill_keeps_its_finished_batches(db, monkeypatch) -> None:
    from pipeline.repositories import filter_fields_fill

    jobs = [await _legacy(db, _job(f"Intern {index}"), None, None) for index in range(4)]
    real, calls = filter_fields_fill._fill_batch, 0

    async def dies_on_the_second_batch(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise ConnectionError("killed")
        return await real(*args, **kwargs)

    monkeypatch.setattr(filter_fields_fill, "_fill_batch", dies_on_the_second_batch)
    with pytest.raises(ConnectionError):
        await filter_fields_fill.fill_filter_fields(db, since=None, batch_size=2)
    assert [(await _row(db, job)).job_type for job in jobs].count("internship") == 2

    monkeypatch.undo()
    assert await filter_fields_fill.fill_filter_fields(db, since=None, batch_size=2) == 2


async def test_an_admins_choice_on_a_manual_job_is_not_overruled(db) -> None:
    from pipeline.repositories.filter_fields_fill import fill_filter_fields

    chosen = await _legacy(db, _job("Intern Program Manager"), "full_time", None)
    blank = await _legacy(db, _job("Marketing Intern"), None, None)
    for job in (chosen, blank):
        await _set(db, job, "source = 'manual'")

    await fill_filter_fields(db, since=None, batch_size=10)

    assert (await _row(db, chosen)).job_type == "full_time"
    assert (await _row(db, blank)).job_type == "internship"


async def test_the_intern_rule_agrees_with_the_backends_regex(db) -> None:
    from pipeline.domain.filter_fields import job_type_from_title

    titles = [
        "Intern", "Intern Accountmanager", "INTERN - Data", "Summer Internship", "Internships", "interns", "Intern/Co-op", "(Intern)",
        "International", "Internal", "Internist", "Praktikum", "Pre-Intern", "Interns' lead",
    ]  # fmt: skip
    for title in titles:
        in_sql = await db.scalar(text(r"SELECT :title ~* '\yintern(ship)?s?\y'"), {"title": title})
        assert (job_type_from_title(title, None) == "internship") is in_sql, title


async def test_a_source_type_beats_an_intern_that_means_internal(db) -> None:
    from pipeline.repositories.filter_fields_fill import fill_filter_fields

    typed = _job("Intern Accountmanager", job_type="full_time")
    await _upsert(db, typed)
    assert (await _row(db, typed)).job_type == "full_time"

    assert await fill_filter_fields(db, since=None) == 0
    assert (await _row(db, typed)).job_type == "full_time"


async def test_a_dry_run_counts_the_rows_and_writes_none(db, caplog) -> None:
    from pipeline.repositories.filter_fields_fill import fill_filter_fields

    jobs = [await _legacy(db, _job(f"Intern {index}"), None, None) for index in range(3)]
    done = _job("Clerk")
    await _upsert(db, done)
    versions = [(await _row(db, job)).xmin for job in jobs]

    with caplog.at_level("INFO"):
        assert await fill_filter_fields(db, since=None, batch_size=2, dry_run=True) == 3

    assert [(await _row(db, job)).xmin for job in jobs] == versions
    assert "would update 3 of 4 active jobs" in caplog.text
    assert await fill_filter_fields(db, since=None, batch_size=2) == 3


async def test_cleanup_commits_the_fill_in_small_batches(db, monkeypatch) -> None:
    """Each filled row writes to every index, so cleanup's own 5000-row pages would lock too much."""
    from pipeline.repositories import filter_fields_fill

    sizes: list[int] = []
    real = filter_fields_fill._fill_batch

    async def recording(*args, **kwargs):
        sizes.append(kwargs["size"])
        return await real(*args, **kwargs)

    monkeypatch.setattr(filter_fields_fill, "_fill_batch", recording)
    await cleanup_locations(session=db, process_all=True, chunk_size=5000)

    assert sizes and max(sizes) <= 1000
