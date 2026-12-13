"""Structure checks for the 0021_job_source_more_ats migration."""

from __future__ import annotations

import importlib.util
from unittest.mock import MagicMock, patch

from internnexus_core.jobs import JobSource

from tests.paths import ALEMBIC_VERSIONS

_MIGRATION_PATH = ALEMBIC_VERSIONS / "0021_job_source_more_ats.py"


def _load():
    spec = importlib.util.spec_from_file_location("migration_0021", _MIGRATION_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_revision_chain() -> None:
    module = _load()
    assert module.revision == "0021_job_source_more_ats"
    assert module.down_revision == "0020_board_last_verified_at"


def test_migration_is_the_only_successor_of_0020() -> None:
    successors = [
        path.name
        for path in ALEMBIC_VERSIONS.glob("*.py")
        if 'down_revision: str | None = "0020_board_last_verified_at"' in path.read_text()
    ]
    assert successors == ["0021_job_source_more_ats.py"]


def test_database_enum_covers_every_core_job_source() -> None:
    initial = (ALEMBIC_VERSIONS / "0001_initial_schema.py").read_text()
    initial_values = {source.value for source in JobSource if f"'{source.value}'" in initial}
    assert initial_values | set(_load()._NEW_SOURCES) == {source.value for source in JobSource}


def test_upgrade_adds_values_idempotently_outside_a_transaction() -> None:
    module = _load()
    ctx = MagicMock()
    with patch.object(module.op, "get_context", return_value=ctx), patch.object(module.op, "execute") as execute:
        module.upgrade()

    ctx.autocommit_block.assert_called_once()
    statements = [call.args[0] for call in execute.call_args_list]
    assert statements == [
        f"ALTER TYPE job_source ADD VALUE IF NOT EXISTS '{source}'"
        for source in ("recruitee", "workable", "rippling", "smartrecruiters")
    ]
