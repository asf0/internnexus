"""Concurrent misses for one key share one computation."""

from __future__ import annotations

import asyncio
import gc

import pytest
from fastapi import HTTPException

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


@pytest.fixture
async def loop_errors():
    """What asyncio would log: unretrieved task exceptions, failures behind a shield."""
    loop = asyncio.get_running_loop()
    reported: list[str] = []
    previous = loop.get_exception_handler()
    loop.set_exception_handler(lambda _loop, context: reported.append(context["message"]))
    yield reported
    loop.set_exception_handler(previous)


@pytest.mark.parametrize("staying", [0, 1])
async def test_a_failure_after_a_caller_left_is_not_logged_as_unhandled(loop_errors, staying: int) -> None:
    cache, work = InMemoryCacheService(), _Work(HTTPException(status_code=503))
    leaving, *others = await _start(1 + staying, cache, "k", work)
    leaving.cancel()
    await asyncio.sleep(0)
    work.release.set()

    results = await asyncio.gather(*others, return_exceptions=True)
    assert [result.status_code for result in results] == [503] * staying
    await asyncio.sleep(0.01)
    del leaving, others, results, work
    gc.collect()
    assert loop_errors == []


async def test_a_client_waits_for_its_own_turn_while_others_go_ahead() -> None:
    cache, turns = InMemoryCacheService(), asyncio.Semaphore(2)
    works = [_Work(index) for index in range(4)]
    mine = [
        asyncio.create_task(get_or_compute(cache, f"mine{index}", work, ttl=60, turns=turns))
        for index, work in enumerate(works[:3])
    ]
    other = asyncio.create_task(get_or_compute(cache, "other", works[3], ttl=60, turns=asyncio.Semaphore(2)))
    await asyncio.sleep(0.01)
    assert [work.runs for work in works] == [1, 1, 0, 1]

    works[0].release.set()
    await asyncio.sleep(0.01)
    assert works[2].runs == 1
    for work in works:
        work.release.set()
    assert await asyncio.gather(*mine, other) == [0, 1, 2, 3]


async def test_leaving_does_not_give_a_client_another_turn() -> None:
    """The work goes on after a disconnect, so it must keep counting against the client."""
    cache, turns = InMemoryCacheService(), asyncio.Semaphore(1)
    abandoned, next_one = _Work(), _Work("next")
    caller = asyncio.create_task(get_or_compute(cache, "a", abandoned, ttl=60, turns=turns))
    await asyncio.sleep(0.01)
    caller.cancel()
    waiting = asyncio.create_task(get_or_compute(cache, "b", next_one, ttl=60, turns=turns))
    await asyncio.sleep(0.01)
    assert next_one.runs == 0

    abandoned.release.set()
    next_one.release.set()
    assert await waiting == "next"
    assert not turns.locked()


async def test_waiting_too_long_for_a_turn_is_a_429_but_cached_values_need_none(monkeypatch) -> None:
    monkeypatch.setattr(single_flight, "TURN_WAIT_SECONDS", 0.01)
    cache, turns, work = InMemoryCacheService(), asyncio.Semaphore(0), _Work()
    await cache.set("cached", "value")

    assert await get_or_compute(cache, "cached", work, ttl=60, turns=turns) == "value"
    with pytest.raises(HTTPException) as refused:
        await get_or_compute(cache, "k", work, ttl=60, turns=turns)
    assert refused.value.status_code == 429
    assert work.runs == 0
