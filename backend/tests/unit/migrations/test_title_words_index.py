"""0027_jobs_title_words_index: DDL and contract with the query's expression."""

from __future__ import annotations

import pytest
from sqlalchemy.dialects import postgresql

from app.services.jobs.keyword_filter import TITLE_WORDS
from tests.migration_helpers import load_migration, setup_fake_index_migration
from tests.paths import BACKEND_DIR

NAME = "0027_jobs_title_words_index"
CREATE_INDEX = (
    "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_jobs_title_words ON jobs USING gin (to_tsvector('english', title))"
)


def test_index_is_registered_as_migration_only() -> None:
    assert f'"{load_migration(NAME).INDEX_NAME}"' in (BACKEND_DIR / "alembic" / "env.py").read_text()


def test_queries_use_the_expression_of_the_index() -> None:
    """The planner ignores the index for any other spelling, even an equivalent one."""
    expression = str(TITLE_WORDS.compile(dialect=postgresql.dialect()))
    assert expression.replace("jobs.title", "title") == load_migration(NAME).TITLE_WORDS


def test_upgrade_builds_the_index_and_then_its_statistics(monkeypatch) -> None:
    module, ddl = setup_fake_index_migration(monkeypatch, NAME, states=[None, True])
    module.upgrade()
    assert ddl == [CREATE_INDEX, "ANALYZE jobs"]


def test_an_invalid_leftover_index_is_rebuilt_and_a_bad_build_fails(monkeypatch) -> None:
    module, ddl = setup_fake_index_migration(monkeypatch, NAME, states=[False, True])
    module.upgrade()
    assert ddl[:2] == ["DROP INDEX CONCURRENTLY IF EXISTS idx_jobs_title_words", CREATE_INDEX]

    module, _ = setup_fake_index_migration(monkeypatch, NAME, states=[None, False])
    with pytest.raises(RuntimeError, match="not valid"):
        module.upgrade()


def test_downgrade_drops_the_index(monkeypatch) -> None:
    module, ddl = setup_fake_index_migration(monkeypatch, NAME)
    module.downgrade()
    assert ddl == ["DROP INDEX CONCURRENTLY IF EXISTS idx_jobs_title_words"]
