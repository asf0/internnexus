from __future__ import annotations

import asyncio

import pytest

from app.services.jobs import catalog_version
from app.services.jobs.catalog_version import CatalogVersion, get_catalog_version


class _Database:
    def __init__(self) -> None:
        self.state = catalog_version.CatalogState(last_run_at="monday", job_changes=3, last_job_change_at="noon", last_seen="noon", running=False)
        self.reads = 0
        self.ready = asyncio.Event()
        self.ready.set()
        self.now = 0.0

    async def read(self, _session_factory):
        self.reads += 1
        state = self.state
        await self.ready.wait()
        if isinstance(state, Exception):
            raise state
        return state

    def change(self, **values) -> None:
        self.state = self.state._replace(**values)

    def let_time_pass(self) -> None:
        self.now += catalog_version.CHECK_SECONDS + 1


@pytest.fixture
def database(monkeypatch: pytest.MonkeyPatch):
    database = _Database()
    catalog_version.reset()
    monkeypatch.setattr(catalog_version, "_read", database.read)
    monkeypatch.setattr(catalog_version, "monotonic", lambda: database.now)
    yield database
    catalog_version.reset()


async def test_the_database_is_asked_once_per_interval(database) -> None:
    database.ready.clear()
    callers = [asyncio.create_task(get_catalog_version()) for _ in range(10)]
    await asyncio.sleep(0)
    database.ready.set()
    first, *others = await asyncio.gather(*callers)
    assert all(other == first for other in others)
    assert await get_catalog_version() == first
    assert database.reads == 1

    database.let_time_pass()
    assert await get_catalog_version() == first
    assert database.reads == 2


@pytest.mark.parametrize(
    "change", [{"last_run_at": "tuesday"}, {"job_changes": 4}, {"last_job_change_at": "midnight"}, {"last_seen": "one"}]
)
async def test_every_kind_of_change_is_a_new_version(database, change) -> None:
    before = await get_catalog_version()
    database.change(**change)
    database.let_time_pass()
    after = await get_catalog_version()
    assert after.key != before.key
    assert after.settled


async def test_a_run_is_one_version_that_never_comes_back(database) -> None:
    keys = [(await get_catalog_version()).key]
    for _ in range(2):  # two runs that leave no trace
        database.change(running=True)
        database.let_time_pass()
        during = await get_catalog_version()
        assert not during.settled
        database.let_time_pass()
        assert await get_catalog_version() == during
        database.change(running=False)
        database.let_time_pass()
        after = await get_catalog_version()
        assert after.settled
        keys += [during.key, after.key]
    assert len(set(keys)) == len(keys)


async def test_invalidate_forces_a_new_read_and_ignores_one_under_way(database) -> None:
    before = await get_catalog_version()
    database.let_time_pass()
    database.ready.clear()
    early = asyncio.create_task(get_catalog_version())
    await asyncio.sleep(0.01)

    database.change(job_changes=4)
    catalog_version.invalidate()
    late = asyncio.create_task(get_catalog_version())
    await asyncio.sleep(0.01)
    database.ready.set()

    assert (await early).key == before.key
    assert (await late).key != before.key
    assert await get_catalog_version() == await late
    assert database.reads == 3


async def test_an_unreadable_version_keeps_the_last_key_but_is_not_settled(database) -> None:
    """The entries under that key are what spares a struggling database."""
    before = await get_catalog_version()
    database.state = OSError("database down")
    database.let_time_pass()

    assert await get_catalog_version() == CatalogVersion(before.key, settled=False)
    await get_catalog_version()
    assert database.reads == 2  # not once per request


async def test_an_unreadable_version_after_an_admin_change_does_not_bring_back_the_old_results(database) -> None:
    before = await get_catalog_version()
    database.state = OSError("database down")
    catalog_version.invalidate()
    first = await get_catalog_version()
    catalog_version.invalidate()
    second = await get_catalog_version()

    assert len({before.key, first.key, second.key}) == 3
    assert not first.settled and not second.settled


async def test_a_slow_read_is_given_up(database, monkeypatch) -> None:
    monkeypatch.setattr(catalog_version, "READ_TIMEOUT_SECONDS", 0.01)
    database.ready.clear()
    assert not (await asyncio.wait_for(get_catalog_version(), timeout=1)).settled


async def test_a_caller_who_leaves_does_not_stop_the_read_for_the_others(database) -> None:
    database.ready.clear()
    leaving, staying = (asyncio.create_task(get_catalog_version()) for _ in range(2))
    await asyncio.sleep(0.01)
    leaving.cancel()
    database.ready.set()
    assert (await staying).settled
    assert database.reads == 1


@pytest.mark.parametrize(
    ("posted_within", "expected"),
    [(None, 10800), ("all", 10800), ("week", 10800), ("30d", 10800), ("7d", 6048), ("24h", 864)],
)
def test_ttl_when_settled(posted_within, expected) -> None:
    assert CatalogVersion("v", settled=True).ttl(300, posted_within) == expected


@pytest.mark.parametrize("posted_within", [None, "24h", "30d"])
def test_ttl_while_jobs_change(posted_within) -> None:
    assert CatalogVersion("v", settled=False).ttl(300, posted_within) == 300
