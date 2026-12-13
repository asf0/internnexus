"""Structure checks for the 0020_board_last_verified_at migration."""

from __future__ import annotations

import importlib.util

from tests.paths import ALEMBIC_VERSIONS

_MIGRATION_PATH = ALEMBIC_VERSIONS / "0020_board_last_verified_at.py"


def _load():
    spec = importlib.util.spec_from_file_location("migration_0020", _MIGRATION_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_revision_chain() -> None:
    module = _load()
    assert module.revision == "0020_board_last_verified_at"
    assert module.down_revision == "0019_maintenance_state"


def test_migration_is_the_only_successor_of_0019() -> None:
    successors = [
        path.name
        for path in ALEMBIC_VERSIONS.glob("*.py")
        if 'down_revision: str | None = "0019_maintenance_state"' in path.read_text()
    ]
    assert successors == ["0020_board_last_verified_at.py"]


def test_column_uses_a_stable_fast_default() -> None:
    """now() is stable, so ADD COLUMN stays metadata-only and existing boards get a grace period."""
    source = _MIGRATION_PATH.read_text()
    assert '"last_verified_at"' in source
    assert "server_default=sa.func.now()" in source
    assert "nullable=False" in source
