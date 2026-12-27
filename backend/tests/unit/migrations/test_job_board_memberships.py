"""Contract and DDL checks for 0023_job_board_memberships and 0024_jobs_embedding_hnsw_active.

The backfill SQL runs against PostgreSQL in
tests/integration/test_job_board_memberships_backfill.py; these guard the
contracts other code depends on.
"""

from __future__ import annotations

import asyncio
from typing import cast

import pytest
from internnexus_core.models import JobBoardMembership, JobBoardSnapshot
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.matching.ranking import rank_matches
from tests.migration_helpers import load_migration, setup_fake_index_migration
from tests.paths import ALEMBIC_VERSIONS


def test_manifest_is_kept_for_rollback_but_never_loaded() -> None:
    """Expand/contract: 0023 must not drop the column the previous image reads."""
    assert "manifest" in JobBoardSnapshot.__table__.c
    assert JobBoardSnapshot.manifest.property.deferred is True
    source = (ALEMBIC_VERSIONS / "0023_job_board_memberships.py").read_text()
    assert "drop_column" not in source


def test_membership_model_matches_the_migration() -> None:
    table = JobBoardMembership.__table__
    assert [c.name for c in table.primary_key.columns] == ["source", "company_slug", "fingerprint"]
    (fk,) = table.foreign_key_constraints
    assert fk.ondelete == "CASCADE"
    assert {i.name for i in table.indexes} == {"idx_job_board_memberships_fingerprint"}


def test_backfill_and_restore_agree_on_the_pending_prefix() -> None:
    module = load_migration("0023_job_board_memberships")
    # Same prefix the pipeline writes (pipeline/repositories/board_snapshots.py).
    assert module.PENDING_PREFIX == "pending:"
    assert f"substr(e.value, {len('pending:') + 1})" in module._BACKFILL_SQL


def test_matching_query_implies_the_partial_hnsw_predicate() -> None:
    """The planner uses the partial index only if rank_matches emits its predicate."""
    module = load_migration("0024_jobs_embedding_hnsw_active")
    assert module.ACTIVE_PREDICATE == "is_active IS TRUE"

    compiled_queries: list[str] = []

    class _CapturingDb:
        async def execute(self, stmt):
            compiled_queries.append(str(stmt.compile(dialect=postgresql.dialect())))

            class _Result:
                def tuples(self):
                    return self

                def all(self) -> list:
                    return []

            return _Result()

    asyncio.run(rank_matches(cast(AsyncSession, _CapturingDb()), [0.1] * 1024, "python intern", 0.5))

    select_sql = [sql for sql in compiled_queries if "FROM jobs" in sql]
    assert len(select_sql) == 1
    assert "jobs.is_active IS true" in select_sql[0]


def test_0024_drops_an_invalid_leftover_before_rebuilding(monkeypatch) -> None:
    module, ddl = setup_fake_index_migration(
        monkeypatch, "0024_jobs_embedding_hnsw_active", states=[False, True]
    )
    module._build("idx_jobs_embedding_hnsw_active", " WHERE is_active IS TRUE")
    assert ddl[0] == "DROP INDEX CONCURRENTLY IF EXISTS idx_jobs_embedding_hnsw_active"
    assert any(sql.startswith("CREATE INDEX CONCURRENTLY") for sql in ddl)


def test_0024_keeps_the_old_index_when_the_new_one_is_not_valid(monkeypatch) -> None:
    module, ddl = setup_fake_index_migration(
        monkeypatch, "0024_jobs_embedding_hnsw_active", states=[None, False]
    )
    with pytest.raises(RuntimeError, match="keeping the existing index"):
        module.upgrade()
    assert "DROP INDEX CONCURRENTLY IF EXISTS idx_jobs_embedding_hnsw" not in ddl
