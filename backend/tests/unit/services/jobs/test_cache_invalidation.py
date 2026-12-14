from __future__ import annotations

from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.infra.cache.cache_service import InMemoryCacheService
from app.services.jobs import cache_invalidation
from app.services.jobs.cache_invalidation import invalidate_job_detail_cache, job_detail_cache_key
from app.services.jobs.related import related_cache_key


async def test_backend_cache_is_cleared_before_frontend_revalidation() -> None:
    cache = InMemoryCacheService()
    job_id, other_id = uuid4(), uuid4()
    for key in (job_detail_cache_key(job_id), related_cache_key(job_id), job_detail_cache_key(other_id)):
        await cache.set(key, {"stale": True})

    async def revalidate(*_args, **_kwargs) -> None:
        # Next refetches from the backend as soon as it is pinged: the stale copy must be gone.
        assert await cache.get(job_detail_cache_key(job_id)) is None
        assert await cache.get(related_cache_key(job_id)) is None

    with (
        patch.object(cache_invalidation, "get_cache_service", return_value=cache),
        patch.object(cache_invalidation, "invalidate_public_job_cache", AsyncMock(side_effect=revalidate)) as ping,
    ):
        await invalidate_job_detail_cache([job_id])

    ping.assert_awaited_once()
    assert await cache.get(job_detail_cache_key(other_id)) == {"stale": True}


async def test_cache_failure_does_not_block_frontend_revalidation() -> None:
    broken = AsyncMock()
    broken.delete.side_effect = RuntimeError("redis down")
    with (
        patch.object(cache_invalidation, "get_cache_service", return_value=broken),
        patch.object(cache_invalidation, "invalidate_public_job_cache", AsyncMock()) as ping,
    ):
        await invalidate_job_detail_cache([uuid4()])
    ping.assert_awaited_once()
