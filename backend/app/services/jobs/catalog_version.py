"""Which state of the jobs a cached search belongs to.

Search results are slow to compute and stay right until jobs change, so they are
cached for hours under keys that contain this version. A new version makes the
old entries unreachable; they expire, or are evicted, unread.

Jobs change when the pipeline runs and when an admin edits one:

* A run that ends (or starts, or crashes) moves the newest date in ``pipeline_runs``.
* While a run is active jobs change all the time, and the version is not
  ``settled``: entries keep the short TTL their caller names. Active means that
  a process holds the pipeline's advisory lock. A row that says "running" does
  not, because a crash leaves it behind; the pipeline tells the two apart the
  same way. A run seen in progress also gets a key of its own, so what was
  cached before it does not come back after it.
* ``--step ingest`` holds the lock but writes no row. If nobody searched meanwhile,
  the newest ``last_seen`` gives it away: every job it adds or updates gets one.
  (One that only took jobs down would go unnoticed.)
* Every admin route that writes jobs adds an ``admin_audit_logs`` row in the same
  transaction. This process also calls ``invalidate``, so it looks again at once;
  others (the MCP server) notice within ``CHECK_SECONDS``.

Nothing announces the commands that hold no lock and write no row (``--step
cleanup``, ``classify`` or ``embed``, and consolidate-categories). There
``LONG_TTL_SECONDS`` is the limit, or twice that for the total shown on a page
that was cached just before its count expired.

A version that cannot be read never fails a request.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime
from time import monotonic, time_ns
from typing import NamedTuple

from internnexus_core.locks import PIPELINE_RUN_LOCK_KEY
from sqlalchemy import func, select, text

from app.infra.db import SessionFactory, get_session_factory
from app.models import AdminAuditLog, Job, PipelineRun
from app.services.jobs.posted_within import POSTED_WITHIN_WINDOWS

logger = logging.getLogger(__name__)

CHECK_SECONDS = 20.0
READ_TIMEOUT_SECONDS = 2.0
LONG_TTL_SECONDS = 3 * 3600
# Jobs drop out of a "last 24 hours" search as time passes, without any change to
# them. Keep such a result for at most this part of its window.
_MAX_WINDOW_DRIFT = 0.01

# How pg_locks shows a lock taken with one bigint key (objsubid = 1).
_PIPELINE_IS_RUNNING = text(
    "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND granted AND objsubid = 1"
    " AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
    f" AND classid::bigint = {PIPELINE_RUN_LOCK_KEY >> 32} AND objid::bigint = {PIPELINE_RUN_LOCK_KEY & 0xFFFFFFFF})"
)


@dataclass(frozen=True, slots=True)
class CatalogVersion:
    """``key`` goes into cache keys. While not ``settled``, jobs may change without a new key."""

    key: str
    settled: bool

    def ttl(self, unsettled: int, posted_within: str | None = None) -> int:
        """Seconds to keep a result computed now; ``unsettled`` is the TTL while jobs keep changing."""
        if not self.settled:
            return unsettled
        window = POSTED_WITHIN_WINDOWS.get(posted_within or "")
        if window is None:  # no window, or the default one of months
            return LONG_TTL_SECONDS
        return min(LONG_TTL_SECONDS, int(window.total_seconds() * _MAX_WINDOW_DRIFT))


class CatalogState(NamedTuple):
    last_run_at: datetime | None
    # With the date alone, a change that commits after one that began later would go unseen.
    job_changes: int
    last_job_change_at: datetime | None
    # None during a run, which would otherwise be a new version every few seconds.
    last_seen: datetime | None
    running: bool


_cache: tuple[float, CatalogVersion] | None = None
_refresh_task: asyncio.Task[CatalogVersion] | None = None
# Bumped by invalidate, so that a read started before it is not kept.
_generation = 0
_running = False
_last_run_seen = 0


def invalidate() -> None:
    """Make the next search look at the database again. Call it after committing a change to jobs."""
    global _cache, _refresh_task, _generation
    _generation += 1
    _cache = None
    _refresh_task = None


def reset() -> None:
    """Forget everything, for tests."""
    global _running, _last_run_seen
    invalidate()
    _running, _last_run_seen = False, 0


async def _read(session_factory: SessionFactory) -> CatalogState:
    changes = select(func.count(), func.max(AdminAuditLog.created_at)).where(AdminAuditLog.target_type == "job")
    # greatest() ignores the missing end of a run in progress.
    last_run = select(func.max(func.greatest(PipelineRun.started_at, PipelineRun.completed_at)))
    async with session_factory() as session:
        # First the lock: a run that ends in between has then already written its end.
        running = bool(await session.scalar(_PIPELINE_IS_RUNNING))
        job_changes, last_job_change_at = (await session.execute(changes)).one()
        last_seen = None if running else await session.scalar(select(func.max(Job.last_seen)))
        return CatalogState(await session.scalar(last_run), job_changes, last_job_change_at, last_seen, running)


def _version(state: CatalogState) -> CatalogVersion:
    global _running, _last_run_seen
    if state.running and not _running:
        _last_run_seen = time_ns()
    _running = state.running
    return CatalogVersion("|".join(map(str, (*state, _last_run_seen))), settled=not state.running)


async def _refresh(session_factory: SessionFactory, generation: int) -> CatalogVersion:
    global _cache
    try:
        state = await asyncio.wait_for(_read(session_factory), timeout=READ_TIMEOUT_SECONDS)
    except Exception:  # noqa: BLE001  # never fail a search for this
        logger.warning("Could not read the catalog version; caching searches for a short time", exc_info=True)
        # The last key keeps its entries in use: a struggling database needs them
        # most. After an admin's change there is no last key.
        known = _cache if generation == _generation else None
        version = CatalogVersion(known[1].key if known else f"unknown-{generation}", settled=False)
    else:
        version = _version(state)
    if generation == _generation:
        _cache = (monotonic(), version)
    return version


async def get_catalog_version(session_factory: SessionFactory | None = None) -> CatalogVersion:
    """The current version, read at most once per ``CHECK_SECONDS`` (or sooner after ``invalidate``)."""
    global _refresh_task
    if _cache is not None and monotonic() - _cache[0] < CHECK_SECONDS:
        return _cache[1]
    task = _refresh_task
    if task is None or task.done() or task.get_loop() is not asyncio.get_running_loop():
        task = asyncio.create_task(_refresh(session_factory or get_session_factory(), _generation))
        _refresh_task = task
    # shield: one caller being cancelled must not cancel the shared read.
    return await asyncio.shield(task)
