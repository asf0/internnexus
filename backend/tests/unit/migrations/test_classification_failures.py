"""Behavior and ORM contract checks for the 0022_classification_failures migration."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from internnexus_core.models import Job

from tests.migration_helpers import load_migration


def test_column_matches_core_model() -> None:
    column = Job.__table__.c.classification_failures
    assert column.nullable is False
    assert column.server_default is not None
    assert str(column.server_default.arg) == "0"


def test_upgrade_adds_column_then_drops_index_concurrently() -> None:
    module = load_migration("0022_classification_failures")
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
