"""Structure checks for the 0022_classification_failures migration."""

from __future__ import annotations

import importlib.util
from unittest.mock import MagicMock, patch

from internnexus_core.models import Job

from tests.paths import ALEMBIC_VERSIONS

_MIGRATION_PATH = ALEMBIC_VERSIONS / "0022_classification_failures.py"


def _load():
    spec = importlib.util.spec_from_file_location("migration_0022", _MIGRATION_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_revision_chain() -> None:
    module = _load()
    assert module.revision == "0022_classification_failures"
    assert module.down_revision == "0021_job_source_more_ats"


def test_migration_is_the_only_successor_of_0021() -> None:
    successors = [
        path.name
        for path in ALEMBIC_VERSIONS.glob("*.py")
        if 'down_revision: str | None = "0021_job_source_more_ats"' in path.read_text()
    ]
    assert successors == ["0022_classification_failures.py"]


def test_column_matches_core_model() -> None:
    column = Job.__table__.c.classification_failures
    assert column.nullable is False
    assert str(column.server_default.arg) == "0"


def test_upgrade_adds_column_then_drops_index_concurrently() -> None:
    module = _load()
    ctx = MagicMock()
    with (
        patch.object(module.op, "get_context", return_value=ctx),
        patch.object(module.op, "add_column") as add_column,
        patch.object(module.op, "execute") as execute,
    ):
        module.upgrade()

    table, column = add_column.call_args.args
    assert table == "jobs"
    assert column.name == "classification_failures"
    assert column.nullable is False
    ctx.autocommit_block.assert_called_once()
    assert [call.args[0] for call in execute.call_args_list] == [
        "DROP INDEX CONCURRENTLY IF EXISTS idx_jobs_inactive_sync"
    ]
