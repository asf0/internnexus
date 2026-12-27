from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from app.infra.cache.cache_service import InMemoryCacheService
from app.services.jobs import cache_invalidation
from app.services.jobs.cache_invalidation import invalidate_job_detail_cache, job_detail_cache_key
from app.services.jobs.related import related_cache_key


async def test_invalidate_job_detail_cache_clears_backend_entries_and_catalog_state() -> None:
    cache = InMemoryCacheService()
    job_id, other_id = uuid4(), uuid4()
    for key in (job_detail_cache_key(job_id), related_cache_key(job_id), job_detail_cache_key(other_id)):
        await cache.set(key, {"stale": True})

    version_invalidate = MagicMock()
    counts_refresh = MagicMock()
    with (
        patch.object(cache_invalidation, "get_cache_service", return_value=cache),
        patch.object(cache_invalidation.catalog_version, "invalidate", version_invalidate),
        patch.object(cache_invalidation.catalog_counts, "refresh_if_known", counts_refresh),
    ):
        await invalidate_job_detail_cache([job_id])

    version_invalidate.assert_called_once()
    counts_refresh.assert_called_once()
    assert await cache.get(job_detail_cache_key(job_id)) is None
    assert await cache.get(related_cache_key(job_id)) is None
    assert await cache.get(job_detail_cache_key(other_id)) == {"stale": True}
    assert not hasattr(cache_invalidation, "invalidate_public_job_cache")


async def test_cache_failure_is_swallowed_and_still_invalidates_catalog_state() -> None:
    broken = AsyncMock()
    broken.delete.side_effect = RuntimeError("redis down")
    version_invalidate = MagicMock()
    counts_refresh = MagicMock()
    with (
        patch.object(cache_invalidation, "get_cache_service", return_value=broken),
        patch.object(cache_invalidation.catalog_version, "invalidate", version_invalidate),
        patch.object(cache_invalidation.catalog_counts, "refresh_if_known", counts_refresh),
    ):
        await invalidate_job_detail_cache([uuid4()])

    version_invalidate.assert_called_once()
    counts_refresh.assert_called_once()
    assert broken.delete.await_count == 1
