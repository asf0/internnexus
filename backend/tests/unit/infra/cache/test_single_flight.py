"""Concurrent misses for one key share one computation."""

from __future__ import annotations

import asyncio

import pytest

from app.infra.cache import InMemoryCacheService, get_or_compute, single_flight


class _Work:
    """A computation that waits to be released and counts its runs."""

    def __init__(self, result: object = "value") -> None:
        self.runs = 0
        self.release = asyncio.Event()
        self.result = result

    async def __call__(self) -> object:
        self.runs += 1
        await self.release.wait()
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


async def _start(count: int, cache, key: str, work: _Work) -> list[asyncio.Task]:
    callers = [asyncio.create_task(get_or_compute(cache, key, work, ttl=60)) for _ in range(count)]
    await asyncio.sleep(0.01)
    return callers


async def test_concurrent_misses_compute_once() -> None:
    cache, work = InMemoryCacheService(), _Work()
    callers = await _start(20, cache, "k", work)
    work.release.set()

    assert await asyncio.gather(*callers) == ["value"] * 20
    assert work.runs == 1
    assert await cache.get("k") == "value"
    assert await get_or_compute(cache, "k", work, ttl=60) == "value"
    assert work.runs == 1
    assert single_flight._in_flight == {}


async def test_different_keys_do_not_share() -> None:
    cache, one, two = InMemoryCacheService(), _Work("one"), _Work("two")
    callers = [*await _start(1, cache, "1", one), *await _start(1, cache, "2", two)]
    one.release.set()
    two.release.set()

    assert await asyncio.gather(*callers) == ["one", "two"]


async def test_a_cancelled_first_caller_does_not_disturb_the_others() -> None:
    cache, work = InMemoryCacheService(), _Work()
    first, *others = await _start(3, cache, "k", work)

    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    work.release.set()

    assert await asyncio.gather(*others) == ["value", "value"]
    assert work.runs == 1


async def test_the_value_is_cached_even_if_every_caller_left() -> None:
    cache, work = InMemoryCacheService(), _Work()
    (only,) = await _start(1, cache, "k", work)
    only.cancel()
    work.release.set()
    await asyncio.sleep(0.01)

    assert await cache.get("k") == "value"


async def test_an_error_reaches_every_caller_and_is_not_cached() -> None:
    cache, work = InMemoryCacheService(), _Work(ValueError("db down"))
    callers = await _start(3, cache, "k", work)
    work.release.set()

    results = await asyncio.gather(*callers, return_exceptions=True)
    assert [str(result) for result in results] == ["db down"] * 3

    work.result = "recovered"
    assert await get_or_compute(cache, "k", work, ttl=60) == "recovered"
    assert work.runs == 2


async def test_a_miss_that_lost_the_race_with_the_store_does_not_recompute() -> None:
    """It read the cache just before the value landed, and got here just after."""

    class _StaleOnce(InMemoryCacheService):
        reads = 0

        async def get(self, key: str):
            self.reads += 1
            return None if self.reads == 1 else await super().get(key)

    cache, work = _StaleOnce(), _Work()
    await cache.set("k", "already there")

    assert await get_or_compute(cache, "k", work, ttl=60) == "already there"
    assert work.runs == 0
