"""Remember admin take-downs, and cover the job-type and work-mode filters.

``jobs.admin_hidden_at`` records that an admin deactivated a job, so the
pipeline does not reactivate it while the posting is still listed upstream.

``idx_jobs_active_filters`` carries the columns the jobs toolbar filters on.
``job_type = 'internship'`` matches about 1% of active rows, but with nothing
to look it up in, counting them read the whole heap.

Expand-only: the previous backend and pipeline images ignore both.

Revision ID: 0026_jobs_admin_hidden_filters
Revises: 0025_jobs_location_facet_index
Create Date: 2026-12-21 00:00:00.000000
"""

from __future__ import annotations

import time
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.exc import OperationalError

revision: str = "0026_jobs_admin_hidden_filters"
down_revision: str | None = "0025_jobs_location_facet_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX_NAME = "idx_jobs_active_filters"

LOCK_TIMEOUT = "3s"
LOCK_ATTEMPTS = 40
LOCK_RETRY_SECONDS = 3.0


def _index_state(name: str) -> bool | None:
    """True if the index is valid, False if invalid (a failed build), None if absent."""
    return (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                "WHERE c.relname = :name AND c.relnamespace = 'public'::regnamespace"
            ),
            {"name": name},
        )
        .scalar()
    )


def _alter_jobs(ddl: str) -> None:
    """Run a catalog-only ALTER TABLE without stalling the site behind it.

    Neither statement rewrites the table, but both need ACCESS EXCLUSIVE. While
    that lock waits for one slow query, every later query on ``jobs`` queues
    behind it, so give up quickly and try again instead. Call it inside an
    autocommit block: a timed-out attempt must not abort the migration.
    """
    op.execute(f"SET lock_timeout = '{LOCK_TIMEOUT}'")
    try:
        for attempt in range(1, LOCK_ATTEMPTS + 1):
            try:
                op.execute(ddl)
                return
            except OperationalError as exc:
                if getattr(exc.orig, "pgcode", None) != "55P03" or attempt == LOCK_ATTEMPTS:
                    raise
                time.sleep(LOCK_RETRY_SECONDS)
    finally:
        # CREATE/DROP INDEX CONCURRENTLY wait for old transactions by design.
        op.execute("RESET lock_timeout")


def upgrade() -> None:
    with op.get_context().autocommit_block():
        # Nullable with no default: a catalog change, no table rewrite.
        _alter_jobs("ALTER TABLE jobs ADD COLUMN IF NOT EXISTS admin_hidden_at TIMESTAMP WITH TIME ZONE")

        # A CREATE INDEX CONCURRENTLY that died leaves an INVALID index
        # behind, which IF NOT EXISTS would then skip rebuilding.
        if _index_state(INDEX_NAME) is False:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME}")
        # ``location`` is deliberately not included: it is unbounded text and a
        # long one would exceed the btree row limit and fail the insert.
        op.execute(
            f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} "
            "ON jobs (posted_at DESC) INCLUDE (job_type, work_mode, country, state, city) "
            "WHERE is_active IS TRUE"
        )
        if _index_state(INDEX_NAME) is not True:
            raise RuntimeError(f"{INDEX_NAME} is not valid after building it")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME}")
        _alter_jobs("ALTER TABLE jobs DROP COLUMN IF EXISTS admin_hidden_at")
