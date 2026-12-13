"""Read and write the single-row maintenance flag.

Readers (the public ``/maintenance`` endpoint the frontend proxy polls, and
every MCP tool call) go through ``get_cached_status``, which caches the row
in-process for a few seconds so it costs no per-request query. A change
therefore reaches other workers and services within the TTL.

Website and ``/api`` traffic is gated by the frontend proxy, which lets admins
through; the backend is not publicly reachable in production, so it does not
gate HTTP requests itself.

Reads **fail open**: if the database cannot be read (or takes longer than
``READ_TIMEOUT_SECONDS``), maintenance is treated as off. A broken status check
must never be the thing that takes the site down.

Refreshes are single-flight per process: when the entry expires, one coroutine
reads the row and concurrent requests await that same read, so a slow database
never sees a burst of status queries.
"""

from __future__ import annotations

import asyncio
import logging
from time import monotonic
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import Insert, insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.infra import db as db_runtime
from app.models import MaintenanceState
from app.schemas.maintenance import MaintenanceStatus

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 5.0
READ_TIMEOUT_SECONDS = 2.0
_SINGLETON_ID = 1

DISABLED_STATUS = MaintenanceStatus(enabled=False)

_cache: tuple[float, MaintenanceStatus] | None = None
_refresh_task: asyncio.Task[MaintenanceStatus] | None = None
# Bumped by invalidate_cache so a read started before it cannot repopulate the cache.
_generation = 0


class MaintenanceModeError(RuntimeError):
    """Raised by non-HTTP entry points (MCP tools) while maintenance is on."""

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or "InternNexus is under maintenance; please try again later.")


def _to_status(row: MaintenanceState | None) -> MaintenanceStatus:
    if row is None:
        return DISABLED_STATUS
    return MaintenanceStatus(enabled=row.enabled, message=row.message, updated_at=row.updated_at)


async def load_status(db: AsyncSession) -> MaintenanceStatus:
    """Read the current flag straight from the database (no cache)."""
    return _to_status(await db.get(MaintenanceState, _SINGLETON_ID, populate_existing=True))


def build_upsert(*, enabled: bool, message: str | None, actor_user_id: UUID | None) -> Insert:
    """Upsert statement for the singleton row, shared by the API and the CLI."""
    values = {
        "enabled": enabled,
        "message": message,
        "updated_by_user_id": actor_user_id,
        "updated_at": func.now(),
    }
    return (
        insert(MaintenanceState)
        .values(id=_SINGLETON_ID, **values)
        .on_conflict_do_update(index_elements=[MaintenanceState.id], set_=values)
    )


async def set_maintenance(
    db: AsyncSession, *, enabled: bool, message: str | None, actor_user_id: UUID | None
) -> None:
    """Stage the new flag on ``db``; the caller commits, then calls ``invalidate_cache``."""
    await db.execute(build_upsert(enabled=enabled, message=message, actor_user_id=actor_user_id))


def invalidate_cache() -> None:
    """Drop this process's cached flag so the next check re-reads it."""
    global _cache, _refresh_task, _generation
    _generation += 1
    _cache = None
    _refresh_task = None


async def _read_status() -> MaintenanceStatus:
    async with db_runtime.AsyncSessionLocal() as session:
        return await load_status(session)


async def _refresh(started_generation: int) -> MaintenanceStatus:
    global _cache
    try:
        status = await asyncio.wait_for(_read_status(), timeout=READ_TIMEOUT_SECONDS)
    except Exception:  # noqa: BLE001  # fail open: any read failure means "not in maintenance"
        logger.warning("Could not read maintenance flag; treating maintenance as off", exc_info=True)
        status = DISABLED_STATUS
    if started_generation == _generation:
        _cache = (monotonic(), status)
    return status


async def get_cached_status() -> MaintenanceStatus:
    """Return the flag, re-reading it at most once per ``CACHE_TTL_SECONDS``."""
    global _refresh_task
    if _cache is not None and monotonic() - _cache[0] < CACHE_TTL_SECONDS:
        return _cache[1]
    task = _refresh_task
    if task is None or task.done() or task.get_loop() is not asyncio.get_running_loop():
        task = asyncio.ensure_future(_refresh(_generation))
        _refresh_task = task
    # shield: one caller being cancelled must not cancel the shared read.
    return await asyncio.shield(task)
