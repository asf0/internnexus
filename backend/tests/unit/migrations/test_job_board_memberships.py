"""Structure checks for 0023_job_board_memberships and 0024_jobs_embedding_hnsw_active.

The backfill SQL runs against PostgreSQL in
tests/integration/test_job_board_memberships_backfill.py; these guard the
revision chain and the contracts other code depends on.
"""

from __future__ import annotations

import importlib.util

from internnexus_core.models import JobBoardMembership, JobBoardSnapshot
from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from tests.paths import ALEMBIC_VERSIONS, BACKEND_DIR


def _load(name: str):
    path = ALEMBIC_VERSIONS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _successors(revision: str) -> list[str]:
    return [
        path.name
        for path in ALEMBIC_VERSIONS.glob("*.py")
        if f'down_revision: str | None = "{revision}"' in path.read_text()
    ]


def test_revision_chain() -> None:
    assert _load("0023_job_board_memberships").down_revision == "0022_classification_failures"
    assert _load("0024_jobs_embedding_hnsw_active").down_revision == "0023_job_board_memberships"
    assert _successors("0022_classification_failures") == ["0023_job_board_memberships.py"]
    assert _successors("0023_job_board_memberships") == ["0024_jobs_embedding_hnsw_active.py"]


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
    module = _load("0023_job_board_memberships")
    # Same prefix the pipeline writes (pipeline/repositories/board_snapshots.py).
    assert module.PENDING_PREFIX == "pending:"
    assert f"substr(e.value, {len('pending:') + 1})" in module._BACKFILL_SQL


def test_matching_query_implies_the_partial_hnsw_predicate() -> None:
    """The planner uses the partial index only if the query repeats its predicate."""
    from app.models import Job

    module = _load("0024_jobs_embedding_hnsw_active")
    assert module.ACTIVE_PREDICATE == "is_active IS TRUE"
    sql = str(select(Job.id).where(Job.is_active.is_(True)).compile(dialect=postgresql.dialect()))
    assert "jobs.is_active IS true" in sql

    ranking = (BACKEND_DIR / "app" / "services" / "matching" / "ranking.py").read_text()
    assert ".where(Job.is_active.is_(True))" in ranking


class _Op:
    """Records 0024's DDL and answers its validity probes from a script."""

    def __init__(self, states):
        self.states = list(states)
        self.ddl: list[str] = []

    def execute(self, sql):
        self.ddl.append(sql)


def _run_0024(monkeypatch, states):
    module = _load("0024_jobs_embedding_hnsw_active")
    fake = _Op(states)
    monkeypatch.setattr(module, "_index_state", lambda _name: fake.states.pop(0))
    monkeypatch.setattr(module.op, "execute", fake.execute)
    return module, fake


def test_0024_drops_an_invalid_leftover_before_rebuilding(monkeypatch) -> None:
    module, fake = _run_0024(monkeypatch, [False, True])
    module._build("idx_jobs_embedding_hnsw_active", " WHERE is_active IS TRUE")
    assert fake.ddl[0] == "DROP INDEX CONCURRENTLY IF EXISTS idx_jobs_embedding_hnsw_active"
    assert any(sql.startswith("CREATE INDEX CONCURRENTLY") for sql in fake.ddl)


def test_0024_keeps_the_old_index_when_the_new_one_is_not_valid(monkeypatch) -> None:
    import pytest

    module, fake = _run_0024(monkeypatch, [None, False])
    monkeypatch.setattr(module.op, "get_context", lambda: _Context())
    with pytest.raises(RuntimeError, match="keeping the existing index"):
        module.upgrade()
    assert "DROP INDEX CONCURRENTLY IF EXISTS idx_jobs_embedding_hnsw" not in fake.ddl


class _Context:
    def autocommit_block(self):
        from contextlib import nullcontext

        return nullcontext()
