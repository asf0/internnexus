"""The admin's job counts and job list equal the slow queries they replaced."""

from __future__ import annotations

import asyncio
import random
from collections import Counter
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, event, func, insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.admin.jobs import _newest_jobs
from app.infra import db as db_runtime
from app.infra.db import get_db, get_session_factory
from app.main import app
from app.models import Admin, AdminAuditLog, AdminRole, Job, JobClick, JobSource, JobType, User
from app.repositories.job import JobRepository
from app.services.jobs import catalog_counts
from tests.auth_helpers import oauth_sign_in

pytestmark = pytest.mark.integration

COUNT = 400


@pytest.fixture
async def headers(client, db_session: AsyncSession) -> dict[str, str]:
    signed_in = (await oauth_sign_in(client, f"admin_{uuid4().hex[:8]}@example.com")).json()
    db_session.add(Admin(id=uuid4(), user_id=signed_in["user"]["id"], role=AdminRole.admin))
    await db_session.commit()
    return {"Authorization": f"Bearer {signed_in['access_token']}"}


@pytest.fixture
async def jobs(db_session: AsyncSession) -> list[dict]:
    """Every column the counts read is NULL somewhere, and some companies have no active job."""
    rng = random.Random(7)
    now = datetime.now(timezone.utc)
    # The model forbids it; the counts must not depend on that. Rolled back with the test.
    await db_session.execute(text("ALTER TABLE jobs ALTER COLUMN company DROP NOT NULL"))
    dates = [now - timedelta(days=days) for days in range(30)]
    rows = [
        {
            "id": uuid4(),
            "fingerprint": f"counts-{uuid4()}",
            "source": JobSource.greenhouse,
            "title": f"Job {index % 50}",
            "company": rng.choice([None, *(f"Company {number}" for number in range(40))]),
            "location": "Berlin",
            "apply_url": "https://example.com/apply",
            "description_text": "desc",
            "job_category": rng.choice([None, "", "a", "a", "a", "b", "b", "c"]),
            "job_type": rng.choice([None, JobType.internship]),
            "posted_at": rng.choice([None, *dates]),
            "last_seen": rng.choice(dates),
            "is_active": index % 3 != 0,
        }
        for index in range(COUNT)
    ]
    for row in rows:
        if row["company"] in ("Company 1", "Company 2"):
            row["is_active"] = False
    # The newest of all are inactive, so ignoring that would show.
    rows[0] |= {"posted_at": now + timedelta(days=1), "last_seen": now + timedelta(days=1), "is_active": False}
    await db_session.execute(insert(Job), rows)
    await db_session.execute(
        insert(JobClick), [{"id": uuid4(), "job_id": rng.choice(rows[:60])["id"]} for _ in range(200)]
    )
    await db_session.commit()
    return rows


async def _slow_counts(db: AsyncSession) -> tuple:
    """The queries of the previous version, word for word."""
    overview = (
        await db.execute(
            select(
                func.count(Job.id).label("total"),
                func.count(Job.id).filter(Job.is_active.is_(True)).label("active"),
                func.count(func.distinct(Job.company)).filter(Job.is_active.is_(True)).label("companies"),
                func.max(Job.last_seen).filter(Job.is_active.is_(True)).label("newest_seen"),
                func.max(Job.posted_at).filter(Job.is_active.is_(True)).label("newest_posted"),
            )
        )
    ).one()
    stats = (
        await db.execute(
            select(
                func.count(Job.id).label("total_jobs"),
                func.count(Job.id).filter(Job.is_active.is_(True)).label("active_jobs"),
                func.count(func.distinct(Job.company)).label("total_companies"),
            ).select_from(Job)
        )
    ).one()
    categories = await db.execute(
        select(Job.job_category, func.count(Job.id).label("count"))
        .where(Job.job_category.isnot(None))
        .group_by(Job.job_category)
        .order_by(func.count(Job.id).desc())
    )
    return overview, stats, {row.job_category: row.count for row in categories.all() if row.job_category}


async def _assert_equal_to_the_slow_counts(client, db_session, headers) -> None:
    overview, stats, categories = await _slow_counts(db_session)

    shown = (await client.get("/admin/overview", headers=headers)).json()["jobs"]
    newest = [None if at is None else datetime.fromisoformat(at) for at in (shown["newest_seen_at"], shown["newest_posted_at"])]
    assert (shown["total"], shown["active"], shown["companies"], *newest) == tuple(overview)

    body = (await client.get("/admin/jobs/stats", headers=headers)).json()
    assert set(body) == {"total_jobs", "active_jobs", "total_companies", "jobs_by_category"}
    assert (body["total_jobs"], body["active_jobs"], body["total_companies"]) == tuple(stats)
    assert body["jobs_by_category"] == categories
    assert list(body["jobs_by_category"].values()) == sorted(categories.values(), reverse=True)


async def test_the_counts_equal_the_slow_queries(client, db_session, headers, jobs) -> None:
    await _assert_equal_to_the_slow_counts(client, db_session, headers)


async def test_the_counts_of_an_empty_table(client, db_session, headers) -> None:
    await db_session.execute(text("DELETE FROM jobs"))
    await db_session.commit()
    await _assert_equal_to_the_slow_counts(client, db_session, headers)


@pytest.mark.parametrize(
    ("method", "indexes", "scans"),
    [
        ("count_by_category", ["idx_jobs_category"], ["Index Only Scan using idx_jobs_category on"]),
        (
            "count_active_jobs_and_companies",
            ["idx_jobs_company_posted_id"],
            ["Index Only Scan using idx_jobs_company_posted_id on"],
        ),
        (
            "newest_active_dates",
            ["idx_jobs_last_seen", "idx_jobs_active_posted_id"],
            ["Index Scan Backward using idx_jobs_last_seen on", "Index Only Scan using idx_jobs_active_posted_id on"],
        ),
    ],
)
async def test_the_counts_can_be_read_from_an_index(db_session, engine, jobs, method, indexes, scans) -> None:
    """``count_companies`` is not here: no index holds the companies of inactive jobs."""
    statements: list[tuple] = []

    def record(_conn, _cursor, statement, parameters, *_rest) -> None:
        if statement.startswith("SELECT"):  # not the test's savepoint
            statements.append((statement, parameters))

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        await getattr(JobRepository(db_session), method)()
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)

    # The table is too small for the planner to choose by itself, so take away
    # its alternatives. Rolled back with the test.
    await db_session.execute(text("ALTER TABLE jobs DROP CONSTRAINT jobs_pkey CASCADE"))
    others = await db_session.execute(text("SELECT indexname FROM pg_indexes WHERE tablename = 'jobs'"))
    for name in set(others.scalars()) - set(indexes):
        await db_session.execute(text(f'DROP INDEX "{name}"'))
    await db_session.execute(text("SET LOCAL enable_seqscan = off"))
    await db_session.execute(text("SET LOCAL enable_bitmapscan = off"))
    connection = await (await db_session.connection()).get_raw_connection()
    [(statement, parameters)] = statements
    rows = await connection.driver_connection.fetch(f"EXPLAIN {statement}", *parameters)
    plan = "\n".join(row[0] for row in rows)
    assert all(scan in plan for scan in scans), plan


async def _all_pages(client, headers, query: str, page_size: int = 37) -> list[dict]:
    found: list[dict] = []
    for page in range(1, 100):
        body = (await client.get(f"/admin/jobs?page={page}&page_size={page_size}{query}", headers=headers)).json()
        if not body["items"]:
            assert body["total"] == len(found)
            return found
        found.extend(body["items"])
    raise AssertionError("too many pages")


@pytest.mark.parametrize("query", ["", "&job_type=internship", "&is_active=false", "&is_active=true", "&category=a"])
async def test_the_job_list_is_newest_first_with_undated_jobs_last(client, db_session, headers, jobs, query) -> None:
    for row in jobs:  # the list shows the company, which it needs
        row["company"] = row["company"] or "None"
    await db_session.execute(text("UPDATE jobs SET company = 'None' WHERE company IS NULL"))
    matches = {
        "": lambda row: True,
        "&job_type=internship": lambda row: row["job_type"] is JobType.internship,
        "&is_active=false": lambda row: not row["is_active"],
        "&is_active=true": lambda row: row["is_active"],
        "&category=a": lambda row: row["job_category"] == "a",
    }[query]
    clicks = Counter((await db_session.execute(select(JobClick.job_id))).scalars())

    found = await _all_pages(client, headers, query)

    rows = [row for row in jobs if matches(row)]
    rows.sort(key=lambda row: row["id"], reverse=True)
    rows.sort(key=lambda row: (row["posted_at"] is None, -row["posted_at"].timestamp() if row["posted_at"] else 0))
    assert [item["id"] for item in found] == [str(row["id"]) for row in rows]
    assert [item["click_count"] for item in found] == [clicks[row["id"]] for row in rows]


async def test_the_two_ways_to_read_the_newest_jobs_agree(client, db_session, headers, jobs, monkeypatch) -> None:
    await db_session.execute(text("UPDATE jobs SET company = 'None' WHERE company IS NULL"))
    through_the_index = await _all_pages(client, headers, "")
    monkeypatch.setattr("app.api.admin.jobs._MAX_INDEXED_OFFSET", 100)  # both, one after the other
    assert await _all_pages(client, headers, "") == through_the_index


async def test_a_job_list_page_counts_only_its_own_clicks(client, db_session, engine, headers, jobs) -> None:
    await db_session.execute(text("UPDATE jobs SET company = 'None' WHERE company IS NULL"))
    statements: list[str] = []

    def record(_conn, _cursor, statement, *_rest) -> None:
        if "job_clicks" in statement:
            statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        assert (await client.get("/admin/jobs", headers=headers)).status_code == 200
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)

    assert len(statements) == 1
    assert "WHERE job_clicks.job_id IN" in statements[0]


async def test_the_job_list_can_still_be_sorted_by_clicks(client, db_session, headers, jobs) -> None:
    await db_session.execute(text("UPDATE jobs SET company = 'None' WHERE company IS NULL"))
    clicks = Counter((await db_session.execute(select(JobClick.job_id))).scalars())

    found = await _all_pages(client, headers, "&sort_by=click_count")

    assert [item["click_count"] for item in found] == sorted((clicks[row["id"]] for row in jobs), reverse=True)
    assert all(item["click_count"] == clicks[UUID(item["id"])] for item in found)


async def test_a_dated_job_added_between_the_two_reads_does_no_harm() -> None:
    """The page after the last dated job is empty; then the count finds more of them than were skipped."""
    statements: list = []

    class _Session:
        async def execute(self, statement):
            statements.append(statement)
            return SimpleNamespace(scalars=lambda: iter([]), scalar_one=lambda: 41)

    assert await _newest_jobs(_Session(), [], offset=40, limit=20) == []  # type: ignore[arg-type]
    assert statements[-1]._offset_clause.value == 0


@pytest.fixture
async def separate_sessions(client, engine, monkeypatch):
    """A session per request and per count, as in production, so everything is committed and cleaned up."""
    factory = async_sessionmaker(engine)

    async def own_session():
        async with factory() as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_db, own_session)
    monkeypatch.setitem(app.dependency_overrides, get_session_factory, lambda: factory)
    # What an admin's change starts has no request to take the factory from.
    monkeypatch.setattr(catalog_counts, "get_session_factory", lambda: factory)
    job, email = _plain_job(), f"admin_{uuid4().hex[:8]}@example.com"
    job_id = job.id
    signed_in = (await oauth_sign_in(client, email)).json()
    user_id = signed_in["user"]["id"]
    async with factory() as session:
        session.add_all([job, Admin(id=uuid4(), user_id=user_id, role=AdminRole.admin)])
        await session.commit()
    yield {"Authorization": f"Bearer {signed_in['access_token']}"}, job_id, engine
    if catalog_counts._refresh_task is not None:
        await asyncio.wait({catalog_counts._refresh_task})
    async with factory() as session:
        await session.execute(delete(AdminAuditLog).where(AdminAuditLog.target_id == job_id))
        await session.execute(delete(Job).where(Job.id == job_id))
        await session.execute(delete(User).where(User.id == user_id))
        await session.commit()


def _plain_job() -> Job:
    return Job(
        id=uuid4(),
        fingerprint=f"counts-{uuid4()}",
        source=JobSource.greenhouse,
        title="Engineer",
        company=f"Company {uuid4()}",
        location="Berlin",
        apply_url="https://example.com/apply",
        description_text="desc",
        is_active=True,
    )


async def test_an_admins_own_edit_shows_in_the_counts(client, separate_sessions) -> None:
    headers, job_id, _ = separate_sessions

    async def active() -> tuple[int, int]:
        overview = (await client.get("/admin/overview", headers=headers)).json()
        stats = (await client.get("/admin/jobs/stats", headers=headers)).json()
        return overview["jobs"]["active"], stats["active_jobs"]

    before = await active()
    assert (await client.delete(f"/admin/jobs/{job_id}", headers=headers)).status_code == 200
    assert catalog_counts._refresh_task is not None
    await asyncio.wait({catalog_counts._refresh_task})

    assert await active() == (before[0] - 1, before[1] - 1)


@pytest.mark.parametrize("path", ["/admin/overview", "/admin/jobs/stats"])
async def test_waiting_for_the_first_count_holds_no_connection(client, separate_sessions, monkeypatch, path) -> None:
    headers, _, engine = separate_sessions
    held: list[int] = []
    load = catalog_counts._load

    async def recording(session_factory):
        held.append(engine.pool.checkedout())
        return await load(session_factory)

    monkeypatch.setattr(catalog_counts, "_load", recording)
    before = engine.pool.checkedout()
    assert (await client.get(path, headers=headers)).status_code == 200
    assert held == [before]


async def test_a_count_that_takes_too_long_is_reported_as_busy(client, separate_sessions, monkeypatch) -> None:
    async def slow(self) -> int:
        await self.session.execute(select(func.pg_sleep(5)))
        return 0

    monkeypatch.setattr(JobRepository, "count_companies", slow)
    monkeypatch.setattr(db_runtime, "HEAVY_QUERY_TIMEOUT_SECONDS", 0.2)
    monkeypatch.setattr(db_runtime, "_heavy_query_slots", asyncio.Semaphore(0))  # nor does it need one of these
    response = await client.get("/admin/jobs/stats", headers=separate_sessions[0])
    assert response.status_code == 503, response.text
