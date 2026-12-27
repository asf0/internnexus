"""0026_jobs_admin_hidden_filters: DDL order and lock handling."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy.exc import OperationalError

from tests.migration_helpers import load_migration, setup_fake_index_migration
from tests.paths import BACKEND_DIR

NAME = "0026_jobs_admin_hidden_filters"
CREATE_INDEX = (
    "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_jobs_active_filters "
    "ON jobs (posted_at DESC) INCLUDE (job_type, work_mode, country, state, city) WHERE is_active IS TRUE"
)
ADD_COLUMN = "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS admin_hidden_at TIMESTAMP WITH TIME ZONE"


def _lock_timeout() -> OperationalError:
    return OperationalError("ALTER", {}, SimpleNamespace(pgcode="55P03"))


def test_index_is_registered_as_migration_only() -> None:
    assert f'"{load_migration(NAME).INDEX_NAME}"' in (BACKEND_DIR / "alembic" / "env.py").read_text()


def test_upgrade_waits_briefly_for_the_table_lock_but_not_for_the_index(monkeypatch) -> None:
    module, ddl = setup_fake_index_migration(monkeypatch, NAME, states=[None, True])
    module.upgrade()
    assert ddl == ["SET lock_timeout = '3s'", ADD_COLUMN, "RESET lock_timeout", CREATE_INDEX]


def test_a_lock_timeout_is_retried(monkeypatch) -> None:
    module, ddl = setup_fake_index_migration(
        monkeypatch, NAME, states=[None, True], failures=[_lock_timeout(), _lock_timeout()]
    )
    module.upgrade()
    assert ddl.count(ADD_COLUMN) == 3
    assert ddl[-1] == CREATE_INDEX


def test_other_errors_and_a_lock_that_never_comes_stop_the_migration(monkeypatch) -> None:
    broken = OperationalError("ALTER", {}, SimpleNamespace(pgcode="53100"))
    module, ddl = setup_fake_index_migration(monkeypatch, NAME, failures=[broken])
    with pytest.raises(OperationalError):
        module.upgrade()
    assert ddl == ["SET lock_timeout = '3s'", ADD_COLUMN, "RESET lock_timeout"]

    module, ddl = setup_fake_index_migration(
        monkeypatch, NAME, failures=[_lock_timeout() for _ in range(500)]
    )
    with pytest.raises(OperationalError):
        module.upgrade()
    assert ddl.count(ADD_COLUMN) == module.LOCK_ATTEMPTS
    assert ddl[-1] == "RESET lock_timeout"


def test_an_invalid_leftover_index_is_rebuilt_and_a_bad_build_fails(monkeypatch) -> None:
    module, ddl = setup_fake_index_migration(monkeypatch, NAME, states=[False, True])
    module.upgrade()
    assert ddl[-2:] == ["DROP INDEX CONCURRENTLY IF EXISTS idx_jobs_active_filters", CREATE_INDEX]

    module, _ = setup_fake_index_migration(monkeypatch, NAME, states=[None, False])
    with pytest.raises(RuntimeError, match="not valid"):
        module.upgrade()


def test_downgrade_drops_both(monkeypatch) -> None:
    module, ddl = setup_fake_index_migration(monkeypatch, NAME)
    module.downgrade()
    assert ddl[0] == "DROP INDEX CONCURRENTLY IF EXISTS idx_jobs_active_filters"
    assert "ALTER TABLE jobs DROP COLUMN IF EXISTS admin_hidden_at" in ddl
