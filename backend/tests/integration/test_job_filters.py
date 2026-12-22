"""Location, job-type, work-mode and keyword filters against PostgreSQL, and in resume matches."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.infra import db as db_runtime
from app.infra.cache import InMemoryCacheService
from app.infra.db import get_db, get_session_factory
from app.main import app
from app.models import Job, JobSource, JobType, SavedJob, WorkMode
from app.schemas.mappers import job_to_match_result
from app.services.jobs.location_filter import find_known_places
from app.services.matching.filters import filter_matches
from tests.auth_helpers import oauth_sign_in

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def fresh_cache(monkeypatch: pytest.MonkeyPatch) -> InMemoryCacheService:
    cache = InMemoryCacheService()
    monkeypatch.setattr("app.api.jobs.get_search_cache_store", lambda: cache)
    return cache


def _job(title: str = "Engineer", **overrides) -> Job:
    values = {
        "id": uuid4(),
        "fingerprint": f"filters-{uuid4()}",
        "source": JobSource.greenhouse,
        "title": title,
        "company": "Filter Co",
        "location": "Somewhere",
        "apply_url": "https://example.com/apply",
        "description_text": "desc",
        "is_active": True,
        "posted_at": datetime.now(timezone.utc),
    }
    values.update(overrides)
    return Job(**values)


def _place(name: str, location: str, city: str | None, state: str | None, country: str | None, copies: int = 1):
    return [_job(name, location=location, city=city, state=state, country=country) for _ in range(copies)]


async def _titles(client, **params: str) -> list[str]:
    response = await client.get("/jobs", params={"page_size": 100, "company": "Filter Co", **params})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == len(body["items"])
    return sorted(item["title"] for item in body["items"])


@pytest.fixture
async def places(db_session: AsyncSession) -> list[Job]:
    jobs = [
        *_place("bengaluru", "Bengaluru, Karnataka, India", "Bengaluru", "Karnataka", "India", copies=2),
        *_place("indianapolis", "Indianapolis, IN", "Indianapolis", "Indiana", "United States", copies=5),
        *_place("sf", "San Francisco, CA", "San Francisco", "California", "United States", copies=10),
        *_place("nyc", "NYC", None, None, None),
        *_place("bay", "San Francisco Bay Area", None, None, "United States"),
        *_place("punctuation", "100%_Remote (EMEA)", None, None, None),
        *_place("tours", "Tours", "Tours", "Centre", "France"),
        *_place("detours", "Detours", "Detours", "Centre", "France"),
    ]
    db_session.add_all(jobs)
    await db_session.commit()
    for job in jobs:
        await db_session.refresh(job)
    return jobs


LOCATION_CASES = {
    # Values the facet offers: equality on the stored columns.
    "India": ["bengaluru"] * 2,
    "Indiana": ["indianapolis"] * 5,
    "San Francisco": ["sf"] * 10,
    "India|San Francisco": ["bengaluru"] * 2 + ["sf"] * 10,
    # The same values typed by hand mean the same thing.
    "india": ["bengaluru"] * 2,
    "san francisco": ["sf"] * 10,
    # Free text: whole words, any case, any of the four columns.
    "nyc": ["nyc"],
    "bay area": ["bay"],
    "San Francisco, CA": ["sf"] * 10,
    "tours": ["tours"],
    "Frisco": [],
    "nyc|India": ["bengaluru"] * 2 + ["nyc"],
    # Literal, whatever it means to a regex or to LIKE.
    "100%_remote": ["punctuation"],
    "(emea)": ["punctuation"],
    ".*": [],
    "[": [],
}


@pytest.mark.parametrize("location", LOCATION_CASES)
async def test_location_means_the_same_in_the_listing_and_in_matches(client, db_session, places, location) -> None:
    expected = LOCATION_CASES[location]
    assert await _titles(client, location=location) == expected

    matches = [job_to_match_result(job, score=0.9, score_breakdown=None) for job in places]
    known = await find_known_places(db_session, location)
    assert sorted(m.title for m in filter_matches(matches, location=location, known_places=known)) == expected


async def test_every_total_agrees_with_the_facet_that_offered_it(client, places) -> None:
    response = await client.get("/jobs/filters/locations", params={"company": "Filter Co"})
    assert response.status_code == 200, response.text

    offered = {}
    pending = response.json()
    while pending:
        entry = pending.pop()
        offered[entry["value"]] = entry["count"]
        pending.extend(entry.get("children") or [])

    assert {"India", "Indiana", "United States", "San Francisco"} <= offered.keys()
    for value, count in offered.items():
        assert len(await _titles(client, location=value)) == count, value


async def test_a_place_only_a_few_rows_name_stays_free_text(client, db_session) -> None:
    """One badly parsed row with city "NYC" must not hide every other "NYC" posting."""
    db_session.add_all([_job("parsed", location="NYC", city="NYC", country="United States"), _job("raw", location="NYC")])
    await db_session.commit()

    assert await _titles(client, location="NYC") == ["parsed", "raw"]


@pytest.fixture
async def typed_jobs(db_session: AsyncSession) -> None:
    db_session.add_all(
        [
            _job("full", job_type=JobType.full_time, work_mode=WorkMode.on_site),
            _job("part", job_type=JobType.part_time, work_mode=WorkMode.hybrid),
            _job("plain"),
        ]
    )
    await db_session.commit()


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"job_type": "full-time"}, ["full"]),
        ({"job_type": "full_time"}, ["full"]),
        ({"job_type": "Full Time|part_time"}, ["full", "part"]),
        ({"work_mode": "on-site"}, ["full"]),
        ({"work_mode": "on_site"}, ["full"]),
        ({"work_mode": "Onsite|hybrid"}, ["full", "part"]),
        ({"job_type": "contract"}, []),
        ({"job_type": "contract|full-time"}, ["full"]),
        ({"work_mode": "moon"}, []),
        ({"job_type": "|"}, ["full", "part", "plain"]),
    ],
)
async def test_job_type_and_work_mode_spellings(client, typed_jobs, params, expected) -> None:
    assert await _titles(client, **params) == expected


@pytest.fixture
async def keyword_jobs(db_session: AsyncSession) -> None:
    db_session.add_all(
        [
            _job("Registered Nurse"),
            _job("Accountant", description_text="Works with every nurse on the ward"),
            _job("C++ Developer"),
            _job("Clerk", description_text="Customer care"),
            _job("Fundraiser", description_text="A not-for-profit charity"),
            _job("Driver", location="Boston"),
            _job("Boston Terrier Groomer"),
        ]
    )
    await db_session.commit()


@pytest.mark.parametrize(
    ("search", "expected"),
    [
        ("nurse", ["Accountant", "Registered Nurse"]),
        ("title:nurse", ["Registered Nurse"]),
        ("description:nurse", ["Accountant"]),
        ('title:"registered nurse"', ["Registered Nurse"]),
        ("title:(nurse OR clerk)", ["Clerk", "Registered Nurse"]),
        ("location:boston", ["Driver"]),
        ("company:nurse", []),
        ("C++", ["C++ Developer"]),
        ("c++ developer", ["C++ Developer"]),
        ("title:C++", ["C++ Developer"]),
        ("title:C#", ["C++ Developer"]),  # both are stored as the word "c"
        ("not-for-profit", ["Fundraiser"]),
        ("not-for-profit AND charity", ["Fundraiser"]),
        ("nurse NOT ward", ["Registered Nurse"]),
        ("nurse NOT title:registered", ["Accountant"]),
        ("accountant OR clerk", ["Accountant", "Clerk"]),
        ("nosuchfield:nurse", ["Accountant", "Registered Nurse"]),
    ],
)
async def test_keyword_syntax(client, keyword_jobs, search, expected) -> None:
    assert await _titles(client, search=search) == expected


async def test_saved_only_listing_and_facet_still_work(client, db_session, places) -> None:
    job_id = places[0].id  # signing in commits, which expires the instances
    signed_in = (await oauth_sign_in(client, f"saved_{uuid4().hex[:8]}@example.com")).json()
    headers = {"Authorization": f"Bearer {signed_in['access_token']}"}
    db_session.add(SavedJob(user_id=signed_in["user"]["id"], job_id=job_id))
    await db_session.commit()

    listing = await client.get("/jobs", params={"saved_only": "true"}, headers=headers)
    facet = await client.get("/jobs/filters/locations", params={"saved_only": "true"}, headers=headers)

    assert [item["title"] for item in listing.json()["items"]] == ["bengaluru"]
    assert [(entry["value"], entry["count"]) for entry in facet.json()] == [("India", 1)]


@pytest.fixture
def real_sessions(engine):
    """Give each request its own session, as in production, and log every statement on ``jobs``,
    except the catalog version's look at the end of one index."""
    factory = async_sessionmaker(engine)
    statements: list[str] = []

    def record(_conn, _cursor, statement, *_rest) -> None:
        if "FROM jobs" in statement and not statement.startswith("SELECT max(jobs.last_seen)"):
            statements.append(statement)

    async def own_session():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = own_session
    app.dependency_overrides[get_session_factory] = lambda: factory
    event.listen(engine.sync_engine, "before_cursor_execute", record)
    yield statements
    event.remove(engine.sync_engine, "before_cursor_execute", record)


async def test_twenty_concurrent_misses_issue_one_query(client, real_sessions) -> None:
    responses = await asyncio.gather(*(client.get("/jobs?company=Nobody") for _ in range(20)))
    assert {response.status_code for response in responses} == {200}
    # The count alone: with nothing to show, the page is not looked up.
    assert len(real_sessions) == 1

    real_sessions.clear()
    responses = await asyncio.gather(*(client.get("/jobs/filters/locations?company=Nobody") for _ in range(20)))
    assert {response.status_code for response in responses} == {200}
    assert len(real_sessions) == 1


async def test_concurrent_pages_share_one_count(client, real_sessions) -> None:
    await asyncio.gather(*(client.get(f"/jobs?company=Nobody&page={page}") for page in range(1, 4)))

    assert len(real_sessions) == 1
    assert "count(*)" in real_sessions[0]


async def test_slow_queries_holding_every_slot_do_not_block_indexed_listings(client, real_sessions, monkeypatch) -> None:
    """The home page is unfiltered; a few slow filters elsewhere must not turn it into a 503."""
    monkeypatch.setattr(db_runtime, "_heavy_query_slots", asyncio.Semaphore(0))
    monkeypatch.setattr(db_runtime, "HEAVY_QUERY_WAIT_SECONDS", 0.05)

    async def status(path: str) -> int:
        return (await client.get(path)).status_code

    for indexed in ("/jobs", "/jobs?company=Nobody", "/jobs?category=none", "/jobs/filters/locations"):
        assert await status(indexed) == 200, indexed
    by_id = f"/jobs?job_type=internship&match_ids={uuid4()}"
    for indexed in (by_id, by_id.replace("/jobs?", "/jobs/filters/locations?")):
        assert await status(indexed) == 200, indexed
    for slow in ("search=x", "location=x", "job_type=internship", "work_mode=remote"):
        assert await status(f"/jobs?{slow}") == 503, slow
    for slow in ("search=x", "category=none", "job_type=internship", "work_mode=remote"):
        assert await status(f"/jobs/filters/locations?{slow}") == 503, slow


async def test_a_filtered_search_takes_a_slot_for_the_count_and_for_the_page(client, keyword_jobs, monkeypatch) -> None:
    from app.services.jobs import search

    taken = 0

    def counting(factory, **options):
        nonlocal taken
        taken += 1
        return db_runtime.heavy_query_session(factory, **options)

    monkeypatch.setattr(search, "heavy_query_session", counting)
    assert await _titles(client, search="nurse")
    assert taken == 2


async def test_saved_only_search_does_not_hold_the_requests_connection(client, engine, real_sessions, monkeypatch) -> None:
    """The search may wait for a slot; the request must not keep a connection meanwhile."""
    from app.api import jobs as jobs_api
    from app.schemas.jobs import JobListResponse
    from app.services.jobs.search import JobSearchService

    held: list[int] = []

    async def search(self, params, client=None):
        held.append(engine.pool.checkedout())
        return JobListResponse(items=[], total=0, page=1, page_size=20)

    async def signed_in(_credentials, db):
        await db.execute(select(1))
        return SimpleNamespace(id=uuid4())

    class _SavedRow:
        def scalars(self):
            return self

        def all(self):
            return [uuid4()]

    real_execute = AsyncSession.execute

    async def execute(self, statement, *args, **kwargs):
        result = await real_execute(self, statement, *args, **kwargs)
        return _SavedRow() if "saved_jobs" in str(statement) else result

    monkeypatch.setattr(JobSearchService, "search", search)
    monkeypatch.setattr(jobs_api, "get_optional_user", signed_in)
    monkeypatch.setattr(AsyncSession, "execute", execute)
    before = engine.pool.checkedout()

    assert (await client.get("/jobs?saved_only=true")).status_code == 200
    assert held == [before]


async def test_a_slow_query_is_cancelled_and_reported_as_busy(client, engine, monkeypatch) -> None:
    from sqlalchemy import func

    from app.services.jobs.location import LocationService

    async def slow(self, _stmt):
        await self.session.execute(select(func.pg_sleep(5)))

    factory = async_sessionmaker(engine)
    app.dependency_overrides[get_session_factory] = lambda: factory
    monkeypatch.setattr(LocationService, "get_location_hierarchy_from_filtered_jobs", slow)
    monkeypatch.setattr(db_runtime, "HEAVY_QUERY_TIMEOUT_SECONDS", 0.2)

    response = await client.get("/jobs/filters/locations?search=x")

    assert response.status_code == 503, response.text
    # Transaction-local: the pooled connection goes back with the server's own setting.
    async with factory() as session:
        assert await session.scalar(select(func.current_setting("statement_timeout"))) == "0"


async def test_slow_reads_get_enough_memory_for_an_exact_page_bitmap(engine) -> None:
    """With less, PostgreSQL rechecks every row of a page, loading each one's search vector."""
    from sqlalchemy import func

    factory = async_sessionmaker(engine)
    work_mem = select(func.pg_size_bytes(func.current_setting("work_mem")))

    async with db_runtime.heavy_query_session(factory) as session:
        # A page takes 64 bytes; leave room above today's 1.1 GB of jobs.
        assert await session.scalar(work_mem) >= 1.5 * 1.1 * 2**30 / 8192 * 64
    async with factory() as session:  # transaction-local, like the timeout
        assert await session.scalar(work_mem) < 1.5 * 1.1 * 2**30 / 8192 * 64


async def test_slow_reads_are_planned_for_their_own_search_words(engine) -> None:
    """A cached generic plan cannot use the text index: whether a word is a stop word is only known with the word."""
    from sqlalchemy import func

    factory = async_sessionmaker(engine)
    async with db_runtime.heavy_query_session(factory) as session:
        assert await session.scalar(select(func.current_setting("plan_cache_mode"))) == "force_custom_plan"
    async with factory() as session:
        assert await session.scalar(select(func.current_setting("plan_cache_mode"))) == "auto"


async def _until(condition: Callable[[], bool]) -> None:
    """Wait for ``condition``, then long enough for anything beyond it to show."""
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.005)
    await asyncio.sleep(0.05)


async def test_one_visitor_cannot_take_every_slot(client, real_sessions, monkeypatch) -> None:
    """Distinct slow filters from one address wait for each other, not for everybody else."""
    from app.api import jobs as jobs_api
    from app.services.jobs.search import JobSearchService

    monkeypatch.setattr(jobs_api, "visitor_key", lambda request: request.headers.get("x-test-visitor"))
    running, release = [], asyncio.Event()

    async def blocked(self, _stmt, params):
        async with db_runtime.heavy_query_session(self._session_factory):
            running.append(params.search)
            await release.wait()
            return 0

    monkeypatch.setattr(JobSearchService, "_count_results", blocked)

    def search(term: str, visitor: str) -> asyncio.Task:
        return asyncio.create_task(client.get(f"/jobs?search={term}", headers={"x-test-visitor": visitor}))

    requests = [search(f"mine{index}", "a") for index in range(4)]
    try:
        await _until(lambda: len(running) == 2)
        requests.append(search("theirs", "b"))
        await _until(lambda: len(running) == 3)
        assert len(running) == 3
        assert "theirs" in running
    finally:
        release.set()
        responses = await asyncio.gather(*requests)
    assert {response.status_code for response in responses} == {200}


async def test_one_visitor_cannot_take_every_slot_through_the_facet(client, real_sessions, monkeypatch) -> None:
    from app.api import jobs as jobs_api
    from app.services.jobs.location import LocationService

    monkeypatch.setattr(jobs_api, "visitor_key", lambda request: request.headers.get("x-test-visitor"))
    running, release = 0, asyncio.Event()

    async def blocked(self, _stmt):
        nonlocal running
        running += 1
        await release.wait()
        return []

    monkeypatch.setattr(LocationService, "get_location_hierarchy_from_filtered_jobs", blocked)

    def facet(term: str, visitor: str) -> asyncio.Task:
        path = f"/jobs/filters/locations?search={term}"
        return asyncio.create_task(client.get(path, headers={"x-test-visitor": visitor}))

    requests = [facet(f"mine{index}", "a") for index in range(4)]
    try:
        await _until(lambda: running == 2)
        assert running == 2
        requests.append(facet("theirs", "b"))
        await _until(lambda: running == 3)
        assert running == 3
    finally:
        release.set()
        responses = await asyncio.gather(*requests)
    assert {response.status_code for response in responses} == {200}
