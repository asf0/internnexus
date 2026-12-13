"""Move board membership out of the ``job_board_snapshots.manifest`` JSONB.

Each board's manifest was a ``{fingerprint: content_hash}`` map, with a
``pending:`` prefix on the hash marking a first miss. Every question asked
of it ("which boards list this job?", "which jobs does no live board list?")
had to expand all of them, because a JSONB key test cannot use a b-tree, and a
changed board rewrote its whole manifest. Now there is one
``job_board_memberships`` row per (board, job), indexed by fingerprint, with
the prefix as a boolean.

The backfill copies every manifest entry. ``board_hash`` is unchanged, and the
pipeline keeps computing it over the same canonical map, so no board looks
changed on the first run after this migration.

This is the expand half. ``manifest`` stays, and the pipeline keeps writing it
on every changed board, so the previous image (which reads it) still works if
a deploy rolls back. Drop it in a later release once this one is settled.

Revision ID: 0023_job_board_memberships
Revises: 0022_classification_failures
Create Date: 2026-12-13 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0023_job_board_memberships"
down_revision: str | None = "0022_classification_failures"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PENDING_PREFIX = "pending:"

_BACKFILL_SQL = f"""
    INSERT INTO job_board_memberships (source, company_slug, fingerprint, content_hash, pending)
    SELECT s.source, s.company_slug, e.key,
           CASE WHEN starts_with(e.value, '{PENDING_PREFIX}')
                THEN substr(e.value, {len(PENDING_PREFIX) + 1}) ELSE e.value END,
           starts_with(e.value, '{PENDING_PREFIX}')
    FROM job_board_snapshots s, jsonb_each_text(s.manifest) e
"""


def upgrade() -> None:
    op.create_table(
        "job_board_memberships",
        sa.Column(
            "source",
            postgresql.ENUM(name="job_source", create_type=False),
            primary_key=True,
        ),
        sa.Column("company_slug", sa.String(length=128), primary_key=True),
        sa.Column("fingerprint", sa.Text(), primary_key=True),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("pending", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.ForeignKeyConstraint(
            ["source", "company_slug"],
            ["job_board_snapshots.source", "job_board_snapshots.company_slug"],
            ondelete="CASCADE",
        ),
    )
    op.execute(_BACKFILL_SQL)
    # Built after the backfill: one sort instead of ~one insert per row.
    op.create_index("idx_job_board_memberships_fingerprint", "job_board_memberships", ["fingerprint"])


def downgrade() -> None:
    # ``manifest`` was kept up to date throughout, so nothing needs restoring.
    op.drop_table("job_board_memberships")
