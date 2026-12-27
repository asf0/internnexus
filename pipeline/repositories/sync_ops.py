"""Batched stale-job deactivation and advisory lock key for the sightings sync path.

Provides ``JOB_SYNC_LOCK_KEY`` (used by ``pipeline.runtime.sync_lock``) and
``batched_mark_stale_jobs_inactive`` (called by ``StepsMixin.step_mark_stale_jobs``
on the legacy sightings sync path). Deactivation uses CTE-based batched locking
with ``ORDER BY id ... FOR UPDATE SKIP LOCKED`` to ensure deterministic lock
ordering, prevent deadlocks, and bound each batch's WAL/lock footprint.
"""

from __future__ import annotations

import logging
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pipeline.repositories.db_retry import with_db_retry
from pipeline.infra.job_cache import invalidate_job_detail_cache

logger = logging.getLogger(__name__)

SYNC_BATCH_SIZE = 5000

# Fixed advisory lock key for the job sync lifecycle.
# 0x494E5445524E0001 — "INTER" + sequence; constant across all pipeline instances.
JOB_SYNC_LOCK_KEY = 0x494E5445524E0001

_MARK_STALE_SQL = """
    WITH batch AS (
        SELECT jobs.id FROM jobs
        WHERE jobs.is_active IS TRUE
          AND jobs.source <> 'manual'::job_source
          AND NOT EXISTS (
              SELECT 1 FROM pipeline_job_sightings sightings
              WHERE sightings.sync_id = :sync_id
                AND sightings.fingerprint = jobs.fingerprint
          )
        ORDER BY jobs.id
        FOR UPDATE SKIP LOCKED
        LIMIT :n
    )
    UPDATE jobs SET is_active = false
    FROM batch WHERE jobs.id = batch.id
    RETURNING jobs.id
"""


async def batched_mark_stale_jobs_inactive(
    session: AsyncSession,
    sync_id: UUID,
    *,
    commit: bool = True,
    batch_size: int = SYNC_BATCH_SIZE,
    max_attempts: int | None = None,
    base_delay: float | None = None,
    max_delay: float | None = None,
) -> int:
    """Mark active non-manual jobs that were not seen this run as inactive.

    Iterates in id-ordered batches of *batch_size*, committing per batch (when
    *commit* is True) to limit the lock-holding window. Each batch attempt is
    wrapped with ``with_db_retry`` for transient deadlock/serialization errors.

    Args:
        session: SQLAlchemy async session.
        sync_id: Synchronization run whose sightings define active jobs.
        commit: Whether to commit after each batch.
        batch_size: Number of rows per batch.

    Returns:
        Number of jobs marked inactive.
    """
    total = 0
    while True:
        changed_ids: list[UUID] = []

        async def _batch() -> int:
            result = await session.execute(
                text(_MARK_STALE_SQL),
                {"n": batch_size, "sync_id": sync_id},
            )
            rows = result.fetchall()
            if commit:
                await session.commit()
            changed_ids.extend(job_id for row in rows if isinstance((job_id := getattr(row, "id", None)), UUID))
            return len(rows)

        n = await with_db_retry(
            _batch,
            max_attempts=max_attempts,
            base_delay=base_delay,
            max_delay=max_delay,
            rollback=session.rollback,
        )
        if changed_ids and commit:
            await invalidate_job_detail_cache(changed_ids)
        total += n
        # FOR UPDATE SKIP LOCKED can return fewer than batch_size rows while
        # more remain, so only an empty batch ends the loop. A batch that
        # makes no progress (rows perpetually locked) is an empty batch.
        if n == 0:
            break
    if total:
        logger.info("Marked %d jobs absent from sync %s as inactive", total, sync_id)
    return total
