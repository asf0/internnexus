"""Authoritative Alembic revision graph integrity checks."""

from __future__ import annotations

from alembic.config import Config
from alembic.script import ScriptDirectory

from tests.paths import BACKEND_DIR


def _script_directory() -> ScriptDirectory:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("path_separator", "os")
    config.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    return ScriptDirectory.from_config(config)


def test_alembic_graph_is_linear_single_head_and_fits_version_column() -> None:
    """Every revision forms a single linear chain with IDs <= 32 chars and callable hooks."""
    script = _script_directory()

    heads = script.get_heads()
    bases = script.get_bases()
    assert len(heads) == 1, f"Expected single Alembic head, got {heads}"
    assert len(bases) == 1, f"Expected single Alembic base, got {bases}"

    revisions = list(script.walk_revisions())
    assert revisions, "No Alembic revisions found"

    seen_down: dict[str | None, str] = {}
    for rev in revisions:
        assert len(rev.revision) <= 32, (
            f"Revision {rev.revision!r} exceeds alembic_version.version_num VARCHAR(32)"
        )
        assert rev.down_revision is None or isinstance(rev.down_revision, str), (
            f"Merge revision {rev.revision!r} breaks linear history: {rev.down_revision!r}"
        )
        assert rev.down_revision not in seen_down, (
            f"Branching migration detected: both {seen_down[rev.down_revision]!r} "
            f"and {rev.revision!r} point to {rev.down_revision!r}"
        )
        seen_down[rev.down_revision] = rev.revision
        assert callable(getattr(rev.module, "upgrade", None)), (
            f"Revision {rev.revision!r} missing callable upgrade()"
        )
        assert callable(getattr(rev.module, "downgrade", None)), (
            f"Revision {rev.revision!r} missing callable downgrade()"
        )
