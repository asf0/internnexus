"""0023's backfill SQL against PostgreSQL.

``manifest`` survives 0023 (expand/contract), so the backfill can be replayed
on the migrated schema inside a transaction that is rolled back.
"""

from __future__ import annotations

import importlib.util
import json

import pytest
from sqlalchemy import text

from tests.paths import ALEMBIC_VERSIONS


def _backfill_sql() -> str:
    path = ALEMBIC_VERSIONS / "0023_job_board_memberships.py"
    spec = importlib.util.spec_from_file_location("migration_0023", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module._BACKFILL_SQL


@pytest.mark.asyncio
async def test_backfill_splits_the_pending_prefix_and_skips_empty_boards(engine) -> None:
    async with engine.connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.execute(text("DELETE FROM job_board_memberships"))
            await connection.execute(text("DELETE FROM job_board_snapshots"))
            for source, slug, manifest in [
                ("greenhouse", "acme", {"fp1": "aaa", "fp2": "pending:bbb"}),
                ("lever", "beta", {"fp1": "ccc"}),
                ("ashby", "empty", {}),
            ]:
                await connection.execute(
                    text(
                        "INSERT INTO job_board_snapshots (source, company_slug, board_hash, manifest, job_count) "
                        "VALUES (CAST(:source AS job_source), :slug, 'h', CAST(:manifest AS jsonb), :n)"
                    ),
                    {"source": source, "slug": slug, "manifest": json.dumps(manifest), "n": len(manifest)},
                )

            await connection.execute(text(_backfill_sql()))

            rows = (
                await connection.execute(
                    text(
                        "SELECT source::text, company_slug, fingerprint, content_hash, pending "
                        "FROM job_board_memberships ORDER BY 1, 2, 3"
                    )
                )
            ).all()
            assert [tuple(row) for row in rows] == [
                ("greenhouse", "acme", "fp1", "aaa", False),
                ("greenhouse", "acme", "fp2", "bbb", True),
                ("lever", "beta", "fp1", "ccc", False),
            ]
        finally:
            await transaction.rollback()
