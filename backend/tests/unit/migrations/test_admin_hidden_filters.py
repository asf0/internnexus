"""0026_jobs_admin_hidden_filters: revision chain, DDL order and lock handling."""

from __future__ import annotations

import importlib.util
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import OperationalError

from tests.paths import ALEMBIC_VERSIONS, BACKEND_DIR

NAME = "0026_jobs_admin_hidden_filters"
CREATE_INDEX = (
    "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_jobs_active_filters "
    "ON jobs (posted_at DESC) INCLUDE (job_type, work_mode, country, state, city) WHERE is_active IS TRUE"
)
ADD_COLUMN = "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS admin_hidden_at TIMESTAMP WITH TIME ZONE"


def _load():
    spec = importlib.util.spec_from_file_location(NAME, ALEMBIC_VERSIONS / f"{NAME}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _lock_timeout() -> OperationalError:
    return OperationalError("ALTER", {}, SimpleNamespace(pgcode="55P03"))


def _run(monkeypatch, states=(), failures=()):
    """Run 0026 against a fake `op`; each ALTER first raises the next of `failures`."""
    module = _load()
    ddl: list[str] = []
    remaining_states, remaining_failures = list(states), list(failures)

    def execute(statement: str) -> None:
        ddl.append(statement)
        if statement.startswith("ALTER") and remaining_failures:
            raise remaining_failures.pop(0)

    monkeypatch.setattr(module, "_index_state", lambda _name: remaining_states.pop(0))
    monkeypatch.setattr(module.op, "execute", execute)
    monkeypatch.setattr(module.op, "get_context", lambda: SimpleNamespace(autocommit_block=nullcontext))
    monkeypatch.setattr(module.time, "sleep", lambda _seconds: None)
    return module, ddl


def test_revision_chain_and_id_fits_the_version_column() -> None:
    module = _load()
    assert module.down_revision == "0025_jobs_location_facet_index"
    assert module.revision == NAME
    assert len(NAME) <= 32  # alembic_version.version_num is VARCHAR(32)


def test_index_is_registered_as_migration_only() -> None:
    assert f'"{_load().INDEX_NAME}"' in (BACKEND_DIR / "alembic" / "env.py").read_text()


def test_upgrade_waits_briefly_for_the_table_lock_but_not_for_the_index(monkeypatch) -> None:
    module, ddl = _run(monkeypatch, states=[None, True])
    module.upgrade()
    assert ddl == ["SET lock_timeout = '3s'", ADD_COLUMN, "RESET lock_timeout", CREATE_INDEX]


def test_a_lock_timeout_is_retried(monkeypatch) -> None:
    module, ddl = _run(monkeypatch, states=[None, True], failures=[_lock_timeout(), _lock_timeout()])
    module.upgrade()
    assert ddl.count(ADD_COLUMN) == 3
    assert ddl[-1] == CREATE_INDEX


def test_other_errors_and_a_lock_that_never_comes_stop_the_migration(monkeypatch) -> None:
    broken = OperationalError("ALTER", {}, SimpleNamespace(pgcode="53100"))
    module, ddl = _run(monkeypatch, failures=[broken])
    with pytest.raises(OperationalError):
        module.upgrade()
    assert ddl == ["SET lock_timeout = '3s'", ADD_COLUMN, "RESET lock_timeout"]

    module, ddl = _run(monkeypatch, failures=[_lock_timeout() for _ in range(500)])
    with pytest.raises(OperationalError):
        module.upgrade()
    assert ddl.count(ADD_COLUMN) == module.LOCK_ATTEMPTS
    assert ddl[-1] == "RESET lock_timeout"


def test_an_invalid_leftover_index_is_rebuilt_and_a_bad_build_fails(monkeypatch) -> None:
    module, ddl = _run(monkeypatch, states=[False, True])
    module.upgrade()
    assert ddl[-2:] == ["DROP INDEX CONCURRENTLY IF EXISTS idx_jobs_active_filters", CREATE_INDEX]

    module, _ = _run(monkeypatch, states=[None, False])
    with pytest.raises(RuntimeError, match="not valid"):
        module.upgrade()


def test_downgrade_drops_both(monkeypatch) -> None:
    module, ddl = _run(monkeypatch)
    module.downgrade()
    assert ddl[0] == "DROP INDEX CONCURRENTLY IF EXISTS idx_jobs_active_filters"
    assert "ALTER TABLE jobs DROP COLUMN IF EXISTS admin_hidden_at" in ddl
