"""Behavior and enum coverage checks for the 0021_job_source_more_ats migration."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from internnexus_core.jobs import JobSource

from tests.migration_helpers import load_migration
from tests.paths import ALEMBIC_VERSIONS


def test_database_enum_covers_every_core_job_source() -> None:
    initial = (ALEMBIC_VERSIONS / "0001_initial_schema.py").read_text()
    initial_values = {source.value for source in JobSource if f"'{source.value}'" in initial}
    module = load_migration("0021_job_source_more_ats")
    assert initial_values | set(module._NEW_SOURCES) == {source.value for source in JobSource}


def test_upgrade_adds_values_idempotently_outside_a_transaction() -> None:
    module = load_migration("0021_job_source_more_ats")
    ctx = MagicMock()
    with (
        patch.object(module.op, "get_context", return_value=ctx),
        patch.object(module.op, "execute") as execute,
    ):
        module.upgrade()

    ctx.autocommit_block.assert_called_once()
    statements = [call.args[0] for call in execute.call_args_list]
    assert statements == [
        f"ALTER TYPE job_source ADD VALUE IF NOT EXISTS '{source}'"
        for source in ("recruitee", "workable", "rippling", "smartrecruiters")
    ]
