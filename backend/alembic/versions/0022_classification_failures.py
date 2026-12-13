"""Count rejected classifications per job and drop the unused inactive-sync index.

``classification_failures`` lets the classify step stop re-sending a job the
LLM keeps answering with something unmappable. Before, such a job matched
``job_category IS NULL`` on every run and was paid for again each time. The
pipeline's upsert resets the count when the title or description changes.
Adding a column with a constant default is a catalog-only change in
PostgreSQL 11+, so no table rewrite.

``idx_jobs_inactive_sync`` served only the sightings-based hard delete of
inactive jobs, which the pipeline no longer has. Dropping it saves an index
update every time a job is deactivated or reactivated.

Revision ID: 0022_classification_failures
Revises: 0021_job_source_more_ats
Create Date: 2026-12-13 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0022_classification_failures"
down_revision: str | None = "0021_job_source_more_ats"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INACTIVE_PREDICATE = "is_active IS FALSE AND source <> 'manual'::job_source"


def upgrade() -> None:
    op.add_column(
        "jobs",
        sa.Column("classification_failures", sa.SmallInteger(), nullable=False, server_default="0"),
    )
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_jobs_inactive_sync")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            f"CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_jobs_inactive_sync ON jobs (id) WHERE {_INACTIVE_PREDICATE}"
        )
    op.drop_column("jobs", "classification_failures")
