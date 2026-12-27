"""What has to be forgotten after an admin changed jobs."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from uuid import UUID

from app.infra.cache.cache_service import get_cache_service
from app.services.jobs import catalog_counts, catalog_version
from app.services.jobs.related import related_cache_key

logger = logging.getLogger(__name__)


def job_detail_cache_key(job_id: UUID) -> str:
    return f"job:v2:{job_id}"


async def _clear_backend_job_cache(job_ids: list[UUID]) -> None:
    """Drop the backend's own cached detail/related entries for these jobs."""
    try:
        cache = get_cache_service()
        for job_id in job_ids:
            await cache.delete(job_detail_cache_key(job_id))
            await cache.delete(related_cache_key(job_id))
    except Exception:  # noqa: BLE001  # cache invalidation is best-effort
        logger.warning("Backend job cache invalidation failed", exc_info=True)


async def invalidate_job_detail_cache(job_ids: Iterable[UUID]) -> None:
    """Drop the cached detail/related entries of these jobs, and every cached search. Call it after the commit."""
    ids = list(job_ids)
    catalog_version.invalidate()
    catalog_counts.refresh_if_known()
    await _clear_backend_job_cache(ids)
