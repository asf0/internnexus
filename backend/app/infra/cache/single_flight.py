"""Share one computation between concurrent cache misses for the same key."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import HTTPException

from app.infra.cache.cache_service import CacheService

TURN_WAIT_SECONDS = 30.0
_in_flight: dict[str, asyncio.Task[Any]] = {}


async def get_or_compute(
    cache: CacheService,
    key: str,
    compute: Callable[[], Awaitable[Any]],
    *,
    ttl: int,
    turns: asyncio.Semaphore | None = None,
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

    ``turns`` limits how many misses one client waits for at a time
    (``heavy_request_turns``). A turn is held until the work is done, not until
    the client stops waiting, or reconnecting would earn another one.
    """
    cached = await cache.get(key)
    if cached is not None:
        return cached
    if turns is None:
        return await _outcome(_join(cache, key, compute, ttl))

    try:
        await asyncio.wait_for(turns.acquire(), timeout=TURN_WAIT_SECONDS)
    except TimeoutError as exc:
        raise HTTPException(
            status_code=429,
            detail="Your previous searches are still running. Please try again in a moment.",
            headers={"Retry-After": "10"},
        ) from exc
    task = _join(cache, key, compute, ttl)
    task.add_done_callback(lambda _done: turns.release())
    return await _outcome(task)


def _join(cache: CacheService, key: str, compute: Callable[[], Awaitable[Any]], ttl: int) -> asyncio.Task[Any]:
    """The running computation for ``key``, started if there is none."""
    task = _in_flight.get(key)
    if task is None or task.done() or task.get_loop() is not asyncio.get_running_loop():
        task = asyncio.create_task(_compute_and_store(cache, key, compute, ttl))
        _in_flight[key] = task
        task.add_done_callback(lambda done: _forget(key, done))
    return task


async def _outcome(task: asyncio.Task[Any]) -> Any:
    # wait() leaves the task running if this caller is cancelled. So does
    # shield(), but that logs a traceback if the task fails afterwards.
    await asyncio.wait({task})
    return task.result()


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
    if not task.cancelled():
        # Every waiter may have left. Reading the exception marks it as handled;
        # otherwise asyncio logs even an expected 503 as "never retrieved".
        task.exception()
