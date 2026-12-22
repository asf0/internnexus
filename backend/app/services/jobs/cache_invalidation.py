"""What has to be forgotten after an admin changed jobs."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from uuid import UUID

from internnexus_core.job_cache import invalidate_public_job_cache

from app.infra.cache.cache_service import get_cache_service
from app.infra.config import get_settings
from app.services.jobs import catalog_counts, catalog_version
from app.services.jobs.related import related_cache_key

logger = logging.getLogger(__name__)


def job_detail_cache_key(job_id: UUID) -> str:
    return f"job:v2:{job_id}"


async def _clear_backend_job_cache(job_ids: list[UUID]) -> None:
    """Drop the backend's own cached detail/related entries for these jobs.

    Must run before the frontend revalidation, otherwise Next refetches the
    stale cached copy from this backend and caches it again.
    """
    try:
        cache = get_cache_service()
        for job_id in job_ids:
            await cache.delete(job_detail_cache_key(job_id))
            await cache.delete(related_cache_key(job_id))
    except Exception:  # noqa: BLE001  # cache invalidation is best-effort
        logger.warning("Backend job cache invalidation failed", exc_info=True)


async def invalidate_job_detail_cache(job_ids: Iterable[UUID]) -> None:
    """Drop the cached pages of these jobs, and every cached search. Call it after the commit."""
    ids = list(job_ids)
    catalog_version.invalidate()
    catalog_counts.refresh_if_known()
    await _clear_backend_job_cache(ids)
    settings = get_settings()
    await invalidate_public_job_cache(
        ids,
        frontend_internal_url=settings.frontend_internal_url,
        secret=settings.job_cache_revalidation_secret,
    )
