"""0025_jobs_location_facet_index: DDL and predicate contract with the facet query."""

from __future__ import annotations

import asyncio
from typing import cast

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.jobs.location import LocationService
from app.services.jobs.search import JobSearchParams, JobSearchService
from tests.migration_helpers import load_migration, setup_fake_index_migration
from tests.paths import BACKEND_DIR

NAME = "0025_jobs_location_facet_index"


def test_index_is_registered_as_migration_only() -> None:
    """Otherwise `alembic check` proposes dropping it (the models do not declare it)."""
    assert f'"{load_migration(NAME).INDEX_NAME}"' in (BACKEND_DIR / "alembic" / "env.py").read_text()


def test_facet_query_implies_the_index_predicate() -> None:
    """The planner can only use the partial index if the query carries its predicate.

    Built through the real search service, so a change to how it expresses
    "active" or the posting window shows up here.
    """
    captured: dict[str, str] = {}

    class _Session:
        async def execute(self, statement):
            captured["sql"] = str(statement.compile(dialect=postgresql.dialect()))

            class _Result:
                def all(self) -> list:
                    return []

            return _Result()

    filtered, _ = JobSearchService().build_filtered_stmt(
        JobSearchParams(page=1, page_size=20, active_only=True), include_location=False
    )
    asyncio.run(
        LocationService(cast(AsyncSession, _Session())).get_location_hierarchy_from_filtered_jobs(
            filtered
        )
    )

    sql = " ".join(captured["sql"].split())
    inner = sql[sql.index("FROM (SELECT") : sql.index(") AS anon_1")]
    assert "jobs.is_active IS true" in inner
    assert "jobs.posted_at >= " in inner  # a bare comparison on the indexed column
    assert "anon_1.country IS NOT NULL" in sql
    # Only the covered columns are read, so the scan never needs the heap.
    selected = inner[len("FROM (SELECT ") : inner.index(" FROM jobs")]
    assert {part.split(" AS ")[0] for part in selected.split(", ")} == {
        "jobs.country",
        "jobs.state",
        "jobs.city",
    }


def test_upgrade_builds_the_index_when_absent(monkeypatch) -> None:
    module, ddl = setup_fake_index_migration(monkeypatch, NAME, states=[None, True])

    module.upgrade()

    assert len(ddl) == 1
    assert ddl[0].startswith(
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_jobs_active_location_facet ON jobs"
    )
    assert "INCLUDE (country, state, city)" in ddl[0]
    assert ddl[0].endswith("WHERE is_active IS TRUE AND country IS NOT NULL")


def test_upgrade_drops_an_invalid_leftover_before_rebuilding(monkeypatch) -> None:
    module, ddl = setup_fake_index_migration(monkeypatch, NAME, states=[False, True])

    module.upgrade()

    assert ddl[0] == "DROP INDEX CONCURRENTLY IF EXISTS idx_jobs_active_location_facet"
    assert ddl[1].startswith("CREATE INDEX CONCURRENTLY")


def test_upgrade_fails_when_the_index_is_not_valid_afterwards(monkeypatch) -> None:
    module, _ = setup_fake_index_migration(monkeypatch, NAME, states=[None, False])

    with pytest.raises(RuntimeError, match="not valid"):
        module.upgrade()


def test_downgrade_drops_the_index_without_blocking(monkeypatch) -> None:
    module, ddl = setup_fake_index_migration(monkeypatch, NAME)

    module.downgrade()

    assert ddl == ["DROP INDEX CONCURRENTLY IF EXISTS idx_jobs_active_location_facet"]
