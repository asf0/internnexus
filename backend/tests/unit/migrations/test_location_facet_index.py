"""0025_jobs_location_facet_index: revision chain and the predicate contract with the facet query."""

from __future__ import annotations

import importlib.util

from sqlalchemy.dialects import postgresql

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
    """The planner can only use the partial index if the query carries its predicate.

    Built through the real search service, so a change to how it expresses
    "active" or the posting window shows up here.
    """
    import asyncio

    from app.services.jobs.location import LocationService
    from app.services.jobs.search import JobSearchParams, JobSearchService

    captured = {}

    class _Session:
        async def execute(self, statement):
            captured["sql"] = str(statement.compile(dialect=postgresql.dialect()))

            class _Result:
                def all(self) -> list:
                    return []

            return _Result()

    filtered, _ = JobSearchService(None, cache=None).build_filtered_stmt(
        JobSearchParams(page=1, page_size=20, active_only=True), include_location=False
    )
    asyncio.run(LocationService(_Session()).get_location_hierarchy_from_filtered_jobs(filtered))

    sql = " ".join(captured["sql"].split())
    inner = sql[sql.index("FROM (SELECT") : sql.index(") AS anon_1")]
    assert "jobs.is_active IS true" in inner
    assert "jobs.posted_at >= " in inner  # a bare comparison on the indexed column
    assert "anon_1.country IS NOT NULL" in sql
    # Only the covered columns are read, so the scan never needs the heap.
    selected = inner[len("FROM (SELECT ") : inner.index(" FROM jobs")]
    assert {part.split(" AS ")[0] for part in selected.split(", ")} == {"jobs.country", "jobs.state", "jobs.city"}


class _Context:
    def autocommit_block(self):
        from contextlib import nullcontext

        return nullcontext()


def _run(monkeypatch, states):
    """Run 0025 against a fake `op`: records DDL, answers validity probes from `states`."""
    module = _load(NAME)
    ddl: list[str] = []
    remaining = list(states)
    monkeypatch.setattr(module, "_index_state", lambda _name: remaining.pop(0))
    monkeypatch.setattr(module.op, "execute", ddl.append)
    monkeypatch.setattr(module.op, "get_context", lambda: _Context())
    return module, ddl


def test_upgrade_builds_the_index_when_absent(monkeypatch) -> None:
    module, ddl = _run(monkeypatch, [None, True])

    module.upgrade()

    assert len(ddl) == 1
    assert ddl[0].startswith("CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_jobs_active_location_facet ON jobs")
    assert ddl[0].endswith("WHERE is_active IS TRUE AND country IS NOT NULL")


def test_upgrade_drops_an_invalid_leftover_before_rebuilding(monkeypatch) -> None:
    module, ddl = _run(monkeypatch, [False, True])

    module.upgrade()

    assert ddl[0] == "DROP INDEX CONCURRENTLY IF EXISTS idx_jobs_active_location_facet"
    assert ddl[1].startswith("CREATE INDEX CONCURRENTLY")


def test_upgrade_fails_when_the_index_is_not_valid_afterwards(monkeypatch) -> None:
    import pytest

    module, _ = _run(monkeypatch, [None, False])

    with pytest.raises(RuntimeError, match="not valid"):
        module.upgrade()


def test_downgrade_drops_the_index_without_blocking(monkeypatch) -> None:
    module, ddl = _run(monkeypatch, [])

    module.downgrade()

    assert ddl == ["DROP INDEX CONCURRENTLY IF EXISTS idx_jobs_active_location_facet"]
