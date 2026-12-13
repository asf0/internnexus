"""Add Recruitee, Workable, Rippling and SmartRecruiters to ``job_source``.

``ALTER TYPE ... ADD VALUE`` cannot be used in the transaction that adds it,
so each runs in an autocommit block; ``IF NOT EXISTS`` makes a re-run safe.

Downgrade is a no-op: PostgreSQL cannot drop an enum value without rebuilding
the type and every column that uses it, and an unused value is harmless.

Revision ID: 0021_job_source_more_ats
Revises: 0020_board_last_verified_at
Create Date: 2026-12-13 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0021_job_source_more_ats"
down_revision: str | None = "0020_board_last_verified_at"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NEW_SOURCES = ("recruitee", "workable", "rippling", "smartrecruiters")


def upgrade() -> None:
    ctx = op.get_context()
    with ctx.autocommit_block():
        for source in _NEW_SOURCES:
            op.execute(f"ALTER TYPE job_source ADD VALUE IF NOT EXISTS '{source}'")


def downgrade() -> None:
    pass
