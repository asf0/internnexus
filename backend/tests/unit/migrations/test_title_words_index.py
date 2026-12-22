"""0027_jobs_title_words_index: revision chain, DDL, and the contract with the query's expression."""

from __future__ import annotations

import importlib.util
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from app.services.jobs.keyword_filter import TITLE_WORDS
from tests.paths import ALEMBIC_VERSIONS, BACKEND_DIR

NAME = "0027_jobs_title_words_index"
CREATE_INDEX = (
    "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_jobs_title_words ON jobs USING gin (to_tsvector('english', title))"
)


def _load():
    spec = importlib.util.spec_from_file_location(NAME, ALEMBIC_VERSIONS / f"{NAME}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(monkeypatch, states=()):
    module = _load()
    ddl: list[str] = []
    remaining = list(states)
    monkeypatch.setattr(module, "_index_state", lambda _name: remaining.pop(0))
    monkeypatch.setattr(module.op, "execute", ddl.append)
    monkeypatch.setattr(module.op, "get_context", lambda: SimpleNamespace(autocommit_block=nullcontext))
    return module, ddl


def test_revision_chain_and_id_fits_the_version_column() -> None:
    module = _load()
    assert module.down_revision == "0026_jobs_admin_hidden_filters"
    assert module.revision == NAME
    assert len(NAME) <= 32  # alembic_version.version_num is VARCHAR(32)


def test_index_is_registered_as_migration_only() -> None:
    assert f'"{_load().INDEX_NAME}"' in (BACKEND_DIR / "alembic" / "env.py").read_text()


def test_queries_use_the_expression_of_the_index() -> None:
    """The planner ignores the index for any other spelling, even an equivalent one."""
    expression = str(TITLE_WORDS.compile(dialect=postgresql.dialect()))
    assert expression.replace("jobs.title", "title") == _load().TITLE_WORDS


def test_upgrade_builds_the_index_and_then_its_statistics(monkeypatch) -> None:
    module, ddl = _run(monkeypatch, states=[None, True])
    module.upgrade()
    assert ddl == [CREATE_INDEX, "ANALYZE jobs"]


def test_an_invalid_leftover_index_is_rebuilt_and_a_bad_build_fails(monkeypatch) -> None:
    module, ddl = _run(monkeypatch, states=[False, True])
    module.upgrade()
    assert ddl[:2] == ["DROP INDEX CONCURRENTLY IF EXISTS idx_jobs_title_words", CREATE_INDEX]

    module, _ = _run(monkeypatch, states=[None, False])
    with pytest.raises(RuntimeError, match="not valid"):
        module.upgrade()


def test_downgrade_drops_the_index(monkeypatch) -> None:
    module, ddl = _run(monkeypatch)
    module.downgrade()
    assert ddl == ["DROP INDEX CONCURRENTLY IF EXISTS idx_jobs_title_words"]
