"""0025_jobs_location_facet_index: revision chain and the predicate contract with the facet query."""

from __future__ import annotations

import importlib.util
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from app.models import Job
from tests.paths import ALEMBIC_VERSIONS, BACKEND_DIR

NAME = "0025_jobs_location_facet_index"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ALEMBIC_VERSIONS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_revision_chain() -> None:
    assert _load(NAME).down_revision == "0024_jobs_embedding_hnsw_active"
    successors = [
        path.name
        for path in ALEMBIC_VERSIONS.glob("*.py")
        if 'down_revision: str | None = "0024_jobs_embedding_hnsw_active"' in path.read_text()
    ]
    assert successors == [f"{NAME}.py"]


def test_index_is_registered_as_migration_only() -> None:
    """Otherwise `alembic check` proposes dropping it (the models do not declare it)."""
    assert f'"{_load(NAME).INDEX_NAME}"' in (BACKEND_DIR / "alembic" / "env.py").read_text()


def test_index_is_built_without_blocking_writes_and_covers_the_facet_columns() -> None:
    source = (ALEMBIC_VERSIONS / f"{NAME}.py").read_text()

    assert "CREATE INDEX CONCURRENTLY IF NOT EXISTS" in source
    assert "autocommit_block()" in source
    assert "INCLUDE (country, state, city)" in source


def test_facet_query_implies_the_index_predicate() -> None:
    """The planner can only use the partial index if the query carries its predicate."""
    from app.services.jobs.location import LocationService

    captured = {}

    class _Session:
        async def execute(self, statement):
            captured["sql"] = str(
                statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
            )

            class _Result:
                def all(self) -> list:
                    return []

            return _Result()

    import asyncio

    filtered = select(Job).where(Job.is_active.is_(True), Job.posted_at >= datetime(2026, 9, 1, tzinfo=timezone.utc))
    asyncio.run(LocationService(_Session()).get_location_hierarchy_from_filtered_jobs(filtered))

    sql = " ".join(captured["sql"].split())
    assert _load(NAME).FACET_PREDICATE == "is_active IS TRUE AND country IS NOT NULL"
    assert "jobs.is_active IS true" in sql
    assert "country IS NOT NULL" in sql
    # Only the covered columns are read, so the scan never needs the heap.
    assert "SELECT jobs.country AS country, jobs.state AS state, jobs.city AS city FROM jobs" in sql
