"""Structure checks for the 0019_maintenance_state migration."""

from __future__ import annotations

import importlib.util

from tests.paths import ALEMBIC_VERSIONS

_MIGRATION_PATH = ALEMBIC_VERSIONS / "0019_maintenance_state.py"


def _load():
    spec = importlib.util.spec_from_file_location("migration_0019", _MIGRATION_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_revision_chain() -> None:
    module = _load()
    assert module.revision == "0019_maintenance_state"
    assert module.down_revision == "0018_embedding_halfvec_1024"


def test_migration_is_the_only_head_successor_of_0018() -> None:
    successors = [
        path.name
        for path in ALEMBIC_VERSIONS.glob("*.py")
        if 'down_revision: str | None = "0018_embedding_halfvec_1024"' in path.read_text()
    ]
    assert successors == ["0019_maintenance_state.py"]


def test_migration_seeds_disabled_singleton_row() -> None:
    source = _MIGRATION_PATH.read_text()
    assert "ck_maintenance_state_singleton" in source
    assert "INSERT INTO maintenance_state (id, enabled) VALUES (1, false)" in source
    assert "autoincrement=False" in source
