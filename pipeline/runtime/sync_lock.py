"""Advisory lock for the job sync lifecycle.

Uses a PostgreSQL session-level advisory lock pinned to a dedicated
``AsyncConnection`` (not an ``AsyncSession``) to ensure the physical DB
connection is held for the lock's entire lifetime. This prevents the
connection from being returned to the pool while the lock is still held,
and avoids idle-in-transaction state during the long ingest step.

The lock auto-releases if the process or DB connection dies (crash,
SIGTERM), which is the exact scenario that caused the deploy-race
deadlock: the old container's lock releases on death, letting the new
container proceed safely.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar

from internnexus_core.locks import PIPELINE_RUN_LOCK_KEY
from sqlalchemy import text

from pipeline.infra.db import async_engine
from pipeline.repositories.sync_ops import JOB_SYNC_LOCK_KEY

logger = logging.getLogger(__name__)

_LOCK_SQL = text("SELECT pg_advisory_lock(:key)")
_UNLOCK_SQL = text("SELECT pg_advisory_unlock(:key)")
_TRY_LOCK_SQL = text("SELECT pg_try_advisory_lock(:key)")

# True while this task already holds the pipeline run lock, so nested entry
# points (CLI -> run_pending_commands -> runner.run) share one lock instead of
# the inner one failing against the outer one's connection.
_run_lock_held: ContextVar[bool] = ContextVar("pipeline_run_lock_held", default=False)


class AnotherRunActiveError(RuntimeError):
    """Another pipeline process holds the run lock; this one must not run."""


@asynccontextmanager
async def null_sync_lock() -> AsyncIterator[None]:
    """No-op async context manager for conditional lock usage."""
    yield


async def _invalidate_safely(conn, label: str) -> None:
    try:
        await conn.invalidate()
    except Exception:  # noqa: BLE001  # best effort
        logger.debug("Could not invalidate the %s connection", label, exc_info=True)


@asynccontextmanager
async def job_sync_lock() -> AsyncIterator[None]:
    """Acquire a session-level advisory lock for the job sync lifecycle.

    The lock spans ingest through stale reconciliation and delete_inactive.
    It prevents concurrent pipeline instances or overlapping sync operations
    from deadlocking on the jobs table.

    Uses ``pg_advisory_lock`` (session-level, not transaction-level) on a
    dedicated ``AsyncConnection`` so per-batch commits in the working
    sessions do not release the lock.

    Yields:
        None while the lock is held.

    Raises:
        Any exception from the guarded block is re-raised after the lock
        is released.
    """
    conn = await async_engine.connect()
    try:
        await conn.execute(_LOCK_SQL, {"key": JOB_SYNC_LOCK_KEY})
        await conn.commit()
        logger.info("Acquired job sync advisory lock")
    except BaseException:
        await _invalidate_safely(conn, "job sync lock")
        await conn.close()
        raise
    try:
        yield
    finally:
        unlocked = False
        try:
            await conn.execute(_UNLOCK_SQL, {"key": JOB_SYNC_LOCK_KEY})
            await conn.commit()
            unlocked = True
            logger.info("Released job sync advisory lock")
        except Exception:  # noqa: BLE001  # unlock failure must not mask the original error
            logger.warning("Failed to release job sync advisory lock", exc_info=True)
        finally:
            if not unlocked:
                await _invalidate_safely(conn, "job sync lock")
            await conn.close()


@asynccontextmanager
async def pipeline_run_lock() -> AsyncIterator[bool]:
    """Try to take the process-wide "a pipeline run is active" lock.

    Distinct from ``JOB_SYNC_LOCK_KEY``, which is taken blocking for the sync
    steps. The backend reads this one from ``pg_locks`` to know that jobs are
    changing (``app/services/jobs/catalog_version.py``).

    Non-blocking (``pg_try_advisory_lock``) and session-level on a dedicated
    connection, like :func:`job_sync_lock`. Yields ``True`` when held (or when
    this task already holds it) and ``False`` when another live process has it,
    in which case the caller must not read or adopt any ``running`` run row:
    its owner is alive. The lock dies with the connection, so a crashed
    process leaves only a stale ``running`` row that the next run may resume.
    """
    if _run_lock_held.get():
        yield True
        return
    conn = await async_engine.connect()
    try:
        acquired = bool((await conn.execute(_TRY_LOCK_SQL, {"key": PIPELINE_RUN_LOCK_KEY})).scalar())
        await conn.commit()
    except BaseException:
        await _invalidate_safely(conn, "run lock")
        await conn.close()
        raise
    if not acquired:
        await conn.close()
        logger.warning("Another pipeline run holds the run lock; not starting")
        yield False
        return
    logger.info("Acquired pipeline run advisory lock")
    token = _run_lock_held.set(True)
    try:
        yield True
    finally:
        _run_lock_held.reset(token)
        unlocked = False
        try:
            await conn.execute(_UNLOCK_SQL, {"key": PIPELINE_RUN_LOCK_KEY})
            await conn.commit()
            unlocked = True
            logger.info("Released pipeline run advisory lock")
        except Exception:  # noqa: BLE001  # unlock failure must not mask the original error
            logger.warning("Failed to release pipeline run advisory lock", exc_info=True)
        finally:
            if not unlocked:
                await _invalidate_safely(conn, "run lock")
            await conn.close()
