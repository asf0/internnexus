"""Text index over job titles alone.

``jobs.search_vector`` covers every field, and its index does not record which
field a word came from. Half of all descriptions mention "manager"; finding the
jobs with it in the title meant parsing the title of each of those. This small
index (about 20 MB for a million jobs) answers that directly. Searches with very
many matches list title matches first, and ``title:`` searches use it too.

Expand-only: the previous images ignore it.

Revision ID: 0027_jobs_title_words_index
Revises: 0026_jobs_admin_hidden_filters
Create Date: 2026-12-22 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0027_jobs_title_words_index"
down_revision: str | None = "0026_jobs_admin_hidden_filters"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX_NAME = "idx_jobs_title_words"
# The planner only uses the index for this exact expression: TITLE_WORDS in
# backend/app/services/jobs/keyword_filter.py.
TITLE_WORDS = "to_tsvector('english', title)"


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


def upgrade() -> None:
    # CONCURRENTLY takes no lock that blocks reads or writes, so unlike 0026's
    # ALTER TABLE this needs no lock_timeout.
    with op.get_context().autocommit_block():
        # A CREATE INDEX CONCURRENTLY that died leaves an INVALID index
        # behind, which IF NOT EXISTS would then skip rebuilding.
        if _index_state(INDEX_NAME) is False:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME}")
        op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} ON jobs USING gin ({TITLE_WORDS})")
        if _index_state(INDEX_NAME) is not True:
            raise RuntimeError(f"{INDEX_NAME} is not valid after building it")
        # An index on an expression has no statistics until the table is analyzed;
        # without them every word looks rare.
        op.execute("ANALYZE jobs")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME}")
