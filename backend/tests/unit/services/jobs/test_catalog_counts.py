"""The admin's job counts: remembered per catalog version, refreshed behind the reader's back."""

from __future__ import annotations

import asyncio

import pytest

from app.services.jobs import catalog_counts
from app.services.jobs.catalog_version import CatalogVersion


class _Database:
    """Counts that change, take as long as the test wants, and may fail."""

    def __init__(self) -> None:
        self.version = CatalogVersion("v1", settled=True)
        self.now = 0.0
        self.counts: object = "one"
        self.reads = 0
        self.ready = asyncio.Event()
        self.ready.set()

    async def load(self, _session_factory) -> object:
        self.reads += 1
        counts = self.counts
        await self.ready.wait()
        if isinstance(counts, Exception):
            raise counts
        return counts

    async def get_version(self, _session_factory=None) -> CatalogVersion:
        return self.version


@pytest.fixture
def database(monkeypatch: pytest.MonkeyPatch):
    database = _Database()
    catalog_counts.reset()
    monkeypatch.setattr(catalog_counts, "_load", database.load)
    monkeypatch.setattr(catalog_counts, "get_catalog_version", database.get_version, raising=False)
    monkeypatch.setattr(catalog_counts, "monotonic", lambda: database.now)
    yield database
    catalog_counts.reset()


async def _visit() -> object:
    return await asyncio.wait_for(catalog_counts.get_catalog_counts(), timeout=1)


async def _settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def test_repeat_visits_read_nothing(database) -> None:
    assert await _visit() == "one"
    database.now += 2 * 3600
    assert await _visit() == "one"
    assert database.reads == 1


async def test_the_first_visitors_share_one_read(database) -> None:
    database.ready.clear()
    visitors = [asyncio.create_task(catalog_counts.get_catalog_counts()) for _ in range(5)]
    await _settle()
    database.ready.set()
    assert await asyncio.gather(*visitors) == ["one"] * 5
    assert database.reads == 1


async def test_after_a_change_the_old_counts_are_answered_at_once_while_new_ones_load(database) -> None:
    await _visit()
    database.version, database.counts = CatalogVersion("v2", settled=True), "two"
    database.ready.clear()

    for _ in range(3):
        assert await _visit() == "one"
        await _settle()
    assert database.reads == 2

    database.ready.set()
    await _settle()
    assert await _visit() == "two"
    assert database.reads == 2


async def test_a_refresh_overtaken_by_another_change_is_followed_by_one_more(database) -> None:
    await _visit()
    database.version, database.counts = CatalogVersion("v2", settled=True), "two"
    database.ready.clear()
    await _visit()
    await _settle()
    database.version, database.counts = CatalogVersion("v3", settled=True), "three"
    database.ready.set()
    await _settle()

    assert await _visit() == "two"
    await _settle()
    assert await _visit() == "three"


async def test_a_failing_refresh_keeps_the_old_counts_and_is_retried(database, caplog) -> None:
    await _visit()
    database.version, database.counts = CatalogVersion("v2", settled=True), OSError("database down")

    assert await _visit() == "one"
    await _settle()
    assert "database down" in caplog.text
    database.counts = "two"
    assert await _visit() == "one"
    await _settle()
    assert await _visit() == "two"


async def test_with_nothing_to_fall_back_on_a_failure_is_reported(database) -> None:
    database.counts = OSError("database down")
    with pytest.raises(OSError, match="database down"):
        await _visit()
    database.counts = "one"
    assert await _visit() == "one"


async def test_counts_are_refreshed_every_few_minutes_while_jobs_keep_changing(database) -> None:
    database.version = CatalogVersion("running", settled=False)
    await _visit()
    database.now += 299
    await _visit()
    await _settle()
    assert database.reads == 1
    database.now += 2
    await _visit()
    await _settle()
    assert database.reads == 2


async def test_an_admin_edit_starts_the_refresh_before_the_next_visit(database) -> None:
    catalog_counts.refresh_if_known()
    await _settle()
    assert database.reads == 0  # nobody has looked at the dashboard

    await _visit()
    database.version, database.counts = CatalogVersion("v2", settled=True), "two"
    catalog_counts.refresh_if_known()
    await _settle()

    assert await _visit() == "two"
    assert database.reads == 2


async def test_a_visitor_who_leaves_does_not_stop_the_read(database) -> None:
    database.ready.clear()
    visitor = asyncio.create_task(catalog_counts.get_catalog_counts())
    await _settle()
    visitor.cancel()
    await _settle()
    database.ready.set()
    await _settle()
    assert await _visit() == "one"
    assert database.reads == 1
