"""Share one computation between concurrent cache misses for the same key."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from app.infra.cache.cache_service import CacheService

_in_flight: dict[str, asyncio.Task[Any]] = {}


async def get_or_compute(
    cache: CacheService, key: str, compute: Callable[[], Awaitable[Any]], *, ttl: int
) -> Any:
    """Return the cached value for ``key``, computing it at most once at a time per process.

    The computation runs in its own task, which every caller (the first one
    included) only waits on: a client that disconnects abandons its wait, not
    the work, and the finished value is still cached. An exception reaches
    every waiter and is not cached.

    ``compute`` therefore outlives the request that started it. It must open
    its own database session (``heavy_query_session``) and never touch a
    request-scoped one. Waiters share the returned object, so treat it as
    read-only.
    """
    cached = await cache.get(key)
    if cached is not None:
        return cached

    task = _in_flight.get(key)
    if task is None or task.done() or task.get_loop() is not asyncio.get_running_loop():
        task = asyncio.create_task(_compute_and_store(cache, key, compute, ttl))
        _in_flight[key] = task
        task.add_done_callback(lambda done: _forget(key, done))
    return await asyncio.shield(task)


async def _compute_and_store(
    cache: CacheService, key: str, compute: Callable[[], Awaitable[Any]], ttl: int
) -> Any:
    # A caller can miss just before the previous computation stored its value
    # and get here just after that one ended.
    cached = await cache.get(key)
    if cached is not None:
        return cached
    value = await compute()
    await cache.set(key, value, ttl=ttl)
    return value


def _forget(key: str, task: asyncio.Task[Any]) -> None:
    if _in_flight.get(key) is task:
        del _in_flight[key]
