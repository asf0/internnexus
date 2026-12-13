"""Index only active jobs' embeddings for HNSW matching.

Matching filters ``is_active`` after the vector scan, and the pipeline never
deletes jobs, so inactive embedded rows pile up in a full index. Every one of
them is a candidate the iterative scan must step over, and once active rows
are a small enough share, ``hnsw.max_scan_tuples`` runs out before the
1000-row rerank pool is filled. A partial index with the query's own
predicate holds active rows only, so the scan barely filters at all.

The new index is built, and checked valid, before the old one is dropped, so
matching always has a usable index. An invalid leftover from a failed earlier
attempt is dropped and rebuilt. Built with the same settings as 0018.

Revision ID: 0024_jobs_embedding_hnsw_active
Revises: 0023_job_board_memberships
Create Date: 2026-12-13 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0024_jobs_embedding_hnsw_active"
down_revision: str | None = "0023_job_board_memberships"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Must stay implied by the WHERE clause in
# backend/app/services/matching/ranking.py, or the planner cannot use it.
ACTIVE_PREDICATE = "is_active IS TRUE"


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


def _build(name: str, where: str) -> None:
    # A CREATE INDEX CONCURRENTLY that died (OOM, cancelled deploy) leaves an
    # INVALID index behind, which IF NOT EXISTS would then skip rebuilding.
    if _index_state(name) is False:
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
    op.execute("SET max_parallel_maintenance_workers = 0")
    op.execute("SET maintenance_work_mem = '512MB'")
    op.execute(
        f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} "
        "ON jobs USING hnsw (description_embedding halfvec_cosine_ops) "
        f"WITH (m = 16, ef_construction = 64){where}"
    )
    op.execute("RESET maintenance_work_mem")
    op.execute("RESET max_parallel_maintenance_workers")
    # Never drop the index matching runs on unless its replacement is usable.
    if _index_state(name) is not True:
        raise RuntimeError(f"{name} is not valid after building it; keeping the existing index")


def upgrade() -> None:
    with op.get_context().autocommit_block():
        _build("idx_jobs_embedding_hnsw_active", f" WHERE {ACTIVE_PREDICATE}")
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_jobs_embedding_hnsw")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        _build("idx_jobs_embedding_hnsw", "")
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_jobs_embedding_hnsw_active")
