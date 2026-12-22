"""How many jobs there are, for the admin dashboard.

Counting reads whole indexes, and for ``companies`` the whole table. The last
counts are therefore kept and answered at once, even when jobs have changed since;
the reader who finds them out of date only starts the next count. Nobody waits,
except the first reader after a restart.

One count runs at a time, in a task and session of its own. It has a slot of its
own too: visitors' searches need the shared ones, and a single extra query cannot
crowd them out.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime
from time import monotonic

from app.infra.db import SessionFactory, get_session_factory, heavy_query_session
from app.repositories.job import JobRepository
from app.services.jobs.catalog_version import get_catalog_version

logger = logging.getLogger(__name__)

_slot = asyncio.Semaphore(1)
# How old counts may be while a pipeline run keeps changing jobs.
_UNSETTLED_TTL_SECONDS = 300


@dataclass(frozen=True, slots=True)
class CatalogCounts:
    total: int
    active: int
    companies: int
    active_companies: int
    newest_seen: datetime | None
    newest_posted: datetime | None
    # Largest first, without the jobs that have no category.
    by_category: dict[str, int]


@dataclass(frozen=True, slots=True)
class _Known:
    version: str
    counted_at: float
    counts: CatalogCounts


_known: _Known | None = None
_refresh_task: asyncio.Task[CatalogCounts] | None = None


def reset() -> None:
    """Forget everything, for tests."""
    global _known, _refresh_task
    _known = None
    _refresh_task = None


async def _load(session_factory: SessionFactory) -> CatalogCounts:
    async with heavy_query_session(session_factory, slots=_slot) as session:
        repository = JobRepository(session)
        categories = await repository.count_by_category()
        active, active_companies = await repository.count_active_jobs_and_companies()
        newest_seen, newest_posted = await repository.newest_active_dates()
        return CatalogCounts(
            total=sum(categories.values()),
            active=active,
            companies=await repository.count_companies(),
            active_companies=active_companies,
            newest_seen=newest_seen,
            newest_posted=newest_posted,
            by_category={
                category: count
                for category, count in sorted(categories.items(), key=lambda item: item[1], reverse=True)
                if category
            },
        )


async def _refresh(session_factory: SessionFactory) -> CatalogCounts:
    global _known
    # Read before counting: a change during the count then leads to another one.
    version = await get_catalog_version(session_factory)
    counts = await _load(session_factory)
    _known = _Known(version.key, monotonic(), counts)
    return counts


def _log_failure(task: asyncio.Task[CatalogCounts]) -> None:
    if not task.cancelled() and (error := task.exception()) is not None:
        logger.warning("Could not count jobs for the admin dashboard: %s", error, exc_info=error)


def _start_refresh(session_factory: SessionFactory) -> asyncio.Task[CatalogCounts]:
    """The running count, started if there is none."""
    global _refresh_task
    task = _refresh_task
    if task is None or task.done() or task.get_loop() is not asyncio.get_running_loop():
        task = _refresh_task = asyncio.create_task(_refresh(session_factory))
        task.add_done_callback(_log_failure)
    return task


def refresh_if_known() -> None:
    """Count again after an admin's change, if anybody has looked at the counts, so that the next look has it."""
    if _known is not None:
        _start_refresh(get_session_factory())


async def get_catalog_counts(session_factory: SessionFactory | None = None) -> CatalogCounts:
    """The latest counts known. Read-only: callers share them."""
    session_factory = session_factory or get_session_factory()
    known = _known
    if known is None:
        task = _start_refresh(session_factory)
        # wait() leaves the count running if this caller is cancelled.
        await asyncio.wait({task})
        return task.result()
    version = await get_catalog_version(session_factory)
    if known.version != version.key or monotonic() - known.counted_at >= version.ttl(_UNSETTLED_TTL_SECONDS):
        _start_refresh(session_factory)
    return known.counts
