"""Covering index for the unfiltered location facet.

The jobs toolbar's location facet groups every active job in the posting
window by (country, state, city). With only ``idx_jobs_posted_at`` to go on,
that read about 445k heap rows (340k buffers, 5-7 s in production, up to 43 s
while the pipeline was writing) just to fetch three short columns.

This partial index carries those columns, so the same query is an index-only
scan over a few thousand pages. Its predicate is the facet query's own.

Revision ID: 0025_jobs_location_facet_index
Revises: 0024_jobs_embedding_hnsw_active
Create Date: 2026-12-20 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025_jobs_location_facet_index"
down_revision: str | None = "0024_jobs_embedding_hnsw_active"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX_NAME = "idx_jobs_active_location_facet"
# Must stay implied by the facet query's WHERE clause, or the planner cannot
# use the index: "is_active IS true" comes from _apply_filters in
# backend/app/services/jobs/search.py, "country IS NOT NULL" from
# backend/app/services/jobs/location.py.
FACET_PREDICATE = "is_active IS TRUE AND country IS NOT NULL"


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
    with op.get_context().autocommit_block():
        # A CREATE INDEX CONCURRENTLY that died leaves an INVALID index
        # behind, which IF NOT EXISTS would then skip rebuilding.
        if _index_state(INDEX_NAME) is False:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME}")
        op.execute(
            f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} "
            "ON jobs (posted_at DESC) INCLUDE (country, state, city) "
            f"WHERE {FACET_PREDICATE}"
        )
        if _index_state(INDEX_NAME) is not True:
            raise RuntimeError(f"{INDEX_NAME} is not valid after building it")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME}")
