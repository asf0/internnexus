"""Searches for words that a large part of all jobs contain."""

from __future__ import annotations

import json
import random
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.expression import ClauseElement, Executable

from app.infra import db as db_runtime
from app.infra.cache import InMemoryCacheService
from app.infra.db import get_session_factory, heavy_query_session
from app.main import app
from app.models import Job, JobSource
from app.services.jobs import search as search_module
from app.services.jobs.search import JobSearchParams, JobSearchService

pytestmark = pytest.mark.integration

COUNT = 300


@pytest.fixture
async def jobs(db_session: AsyncSession) -> dict[UUID, dict]:
    """Every job mentions "manager" and "python"; some have one or both in the title, several share a date."""
    rng = random.Random(5)
    now = datetime.now(timezone.utc)
    rows = [
        {
            "id": uuid4(),
            "fingerprint": f"common-{uuid4()}",
            "source": JobSource.greenhouse,
            "title": rng.choice(["Manager", "Managing Director", "Python Manager", "Clerk", "Driver", "Python Clerk"]),
            "company": rng.choice(["Manager Partners", "Acme"]),
            "location": rng.choice(["Berlin", "Manager City"]),
            "apply_url": "https://example.com/apply",
            "description_text": " ".join(
                ["manager"] * rng.randint(1, 5) + ["python"] * rng.randint(1, 3) + ["teamwork"] * (rng.random() < 0.8)
            ),
            "is_active": True,
            # A few without a date, which only posted_within=all lists: they come last.
            "posted_at": now - timedelta(days=rng.randint(1, 40)) if rng.random() < 0.95 else None,
        }
        for _ in range(COUNT)
    ]
    await db_session.execute(insert(Job), rows)
    return {row["id"]: row for row in rows}


@pytest.fixture
def service(db_session: AsyncSession) -> JobSearchService:
    return JobSearchService(session_factory=app.dependency_overrides[get_session_factory]())


@pytest.fixture(autouse=True)
def shared_session(client) -> None:
    """``client`` makes every session the test's own, which sees the uncommitted rows."""


async def _all_pages(service: JobSearchService, page_size: int = 7, **params) -> list[UUID]:
    found: list[UUID] = []
    page = 1
    while True:
        result = await service.search(JobSearchParams(page=page, page_size=page_size, **params))
        assert result.total >= len(found)
        if not result.items:
            assert len(found) == result.total
            return found
        found.extend(item.id for item in result.items)
        page += 1


def _newest_first(rows: list[dict]) -> list[UUID]:
    def key(row: dict) -> tuple:
        posted_at = row["posted_at"]
        return (posted_at is None, -posted_at.timestamp() if posted_at else 0, row["id"])

    return [row["id"] for row in sorted(rows, key=key)]


@pytest.mark.parametrize(
    ("params", "in_title"),
    [
        ({"search": "manager"}, lambda title: "Manag" in title),
        ({"search": "manager", "posted_within": "all"}, lambda title: "Manag" in title),
        ({"search": "python manager"}, lambda title: title == "Python Manager"),
        ({"search": "python manager", "match_mode": "any"}, lambda title: "Manag" in title or "Python" in title),
        ({"search": "python OR manager"}, lambda title: "Manag" in title or "Python" in title),
        ({"search": '"manager manager" OR python'}, lambda title: "Python" in title),
        ({"search": "manager NOT nosuchword"}, lambda title: "Manag" in title),
        # Only words a title may contain decide; here every match has them.
        ({"search": "title:python"}, lambda title: True),
        ({"search": "description:manager python"}, lambda title: "Python" in title),
        ({"search": "NOT nosuchword"}, lambda title: False),
    ],
)
async def test_many_matches_put_title_matches_first_then_the_newest(
    service, jobs, monkeypatch, params, in_title
) -> None:
    monkeypatch.setattr(search_module, "MAX_RANKED_MATCHES", 5)

    found = await _all_pages(service, **params)

    rows = [jobs[job_id] for job_id in found]
    expected = _newest_first([row for row in rows if in_title(row["title"])]) + _newest_first(
        [row for row in rows if not in_title(row["title"])]
    )
    assert found == expected
    assert len(found) == len(set(found)) > 40  # every match once, over many pages


@pytest.mark.parametrize("search", ["manager", "python manager", "title:manager", "manager OR clerk"])
async def test_few_matches_keep_the_exact_ranking(service, jobs, db_session, monkeypatch, search) -> None:
    total = (await service.search(JobSearchParams(search=search))).total
    monkeypatch.setattr(search_module, "MAX_RANKED_MATCHES", total)

    stmt, _ = service.build_filtered_stmt(JobSearchParams(search=search))
    assert "ts_rank_cd" in str(stmt)
    ranked = (await db_session.execute(stmt.with_only_columns(Job.id))).scalars().all()
    assert await _all_pages(service, search=search) == list(ranked)


async def test_the_order_does_not_change_while_somebody_is_paging(service, jobs, monkeypatch) -> None:
    """A count that is refreshed, and now lies across the limit, must not reorder the later pages."""
    service.cache = InMemoryCacheService()
    monkeypatch.setattr(search_module, "MAX_RANKED_MATCHES", COUNT)
    first = await service.search(JobSearchParams(search="manager", page_size=50))

    await service.cache.delete_pattern("jobs:count:*")
    monkeypatch.setattr(search_module, "MAX_RANKED_MATCHES", 5)
    rest = [await service.search(JobSearchParams(search="manager", page_size=50, page=page)) for page in range(2, 7)]

    found = [item.id for result in (first, *rest) for item in result.items]
    assert len(found) == len(set(found)) == sum(row["posted_at"] is not None for row in jobs.values())


class _Explain(Executable, ClauseElement):
    inherit_cache = False

    def __init__(self, statement) -> None:
        self.statement = statement


@compiles(_Explain)
def _compile_explain(element, compiler, **kwargs) -> str:
    return "EXPLAIN (FORMAT JSON) " + compiler.process(element.statement, **kwargs)


async def _plan(session: AsyncSession, statement) -> list[dict]:
    """Every node of the statement's plan."""
    raw = (await session.execute(_Explain(statement))).scalar()
    nodes, pending = [], [(json.loads(raw) if isinstance(raw, str) else raw)[0]["Plan"]]
    while pending:
        nodes.append(pending.pop())
        pending.extend(nodes[-1].get("Plans", []))
    return nodes


@pytest.mark.parametrize("filters", [{}, {"company": "Acme"}, {"posted_within": "30d"}, {"job_type": "internship"}])
async def test_a_word_in_most_jobs_is_looked_up_in_the_text_index(service, jobs, db_session, filters) -> None:
    """The planner does not know that reading a vector for a filter costs more than the row itself."""
    # Enough rows that the size of the index, which earlier tests leave bloated, does not decide.
    await db_session.execute(
        text(
            "INSERT INTO jobs (id, fingerprint, source, title, company, location, apply_url, description_text, posted_at)"
            " SELECT gen_random_uuid(), 'filler-' || n, 'greenhouse', 'Clerk', 'Acme', 'Berlin', 'https://example.com',"
            " CASE WHEN n % 10 < 9 THEN 'teamwork' ELSE 'alone' END, now() - n % 40 * interval '1 day'"
            " FROM generate_series(1, 3000) n"
        )
    )
    await db_session.execute(text("ANALYZE jobs"))
    stmt, _ = service.build_filtered_stmt(JobSearchParams(search="teamwork", active_only=True, **filters))
    factory = app.dependency_overrides[get_session_factory]()

    async with heavy_query_session(factory, text_search=True) as session:
        nodes = await _plan(session, stmt.order_by(None).with_only_columns(func.count(), maintain_column_froms=True))

    assert "idx_jobs_search_vector" in {node.get("Index Name") for node in nodes}
    assert not [node for node in nodes if "search_vector" in node.get("Filter", "")]


async def test_only_text_searches_change_how_queries_are_planned(engine) -> None:
    from sqlalchemy.ext.asyncio import async_sessionmaker

    factory = async_sessionmaker(engine)
    setting = select(func.current_setting("cpu_tuple_cost"))
    async with db_runtime.heavy_query_session(factory, text_search=True) as session:
        assert await session.scalar(setting) == "10"
    async with db_runtime.heavy_query_session(factory) as session:
        assert await session.scalar(setting) == "0.01"
    async with factory() as session:
        assert await session.scalar(setting) == "0.01"


async def test_title_searches_use_the_title_index(service, jobs, db_session) -> None:
    """Also checks that the query's expression is the index's."""
    stmt, _ = service.build_filtered_stmt(JobSearchParams(search="title:manager"))
    factory = app.dependency_overrides[get_session_factory]()
    async with heavy_query_session(factory, text_search=True) as session:
        nodes = await _plan(session, stmt.order_by(None).with_only_columns(Job.id))

    assert "idx_jobs_title_words" in {node.get("Index Name") for node in nodes}
    assert "idx_jobs_search_vector" not in {node.get("Index Name") for node in nodes}


@pytest.mark.parametrize(("query", "expected"), [("search=manager", True), ("job_type=internship", False)])
async def test_the_location_facet_is_planned_for_text_search_too(client, monkeypatch, query, expected) -> None:
    from app.api import jobs as jobs_api
    from app.services.jobs import search as search_service_module

    asked: list[bool] = []

    def recording(factory, *, text_search: bool = False):
        asked.append(text_search)
        return heavy_query_session(factory, text_search=text_search)

    monkeypatch.setattr(search_service_module, "heavy_query_session", recording)
    monkeypatch.setattr(jobs_api, "get_search_cache_store", InMemoryCacheService)

    assert (await client.get(f"/jobs/filters/locations?{query}")).status_code == 200
    assert asked == [expected]
