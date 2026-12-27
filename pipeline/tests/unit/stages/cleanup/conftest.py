"""Shared in-memory fakes for cleanup unit tests."""

from __future__ import annotations

from unittest.mock import Mock

import pytest

from pipeline.repositories import LocationUpdate
from pipeline.stages.cleanup import location_parser as parser_mod
from pipeline.stages.cleanup.location.cache import ParsedLocation


class FakeLocationCache:
    """In-memory cache storing real ParsedLocation objects."""

    def __init__(self) -> None:
        self._store: dict[str, ParsedLocation] = {}

    def get(self, location: str) -> ParsedLocation | None:
        return self._store.get(location)

    def set(self, location: str, result: ParsedLocation) -> None:
        self._store[location] = result

    def preload(self, location: str, result: ParsedLocation) -> None:
        self._store[location] = result


class FakeCleanupJobRepo:
    """In-memory JobRepository double recording pagination and location updates."""

    def __init__(self, session=None) -> None:
        self._session = session
        self._jobs: list = []
        self._total_count = 0
        self._max_page_size = 0
        self.captured_updates: list[list[LocationUpdate]] = []
        self.pagination_calls: list[dict] = []

    def load(self, jobs, total_count: int, max_page_size: int = 0) -> None:
        self._jobs = list(jobs)
        self._total_count = total_count
        self._max_page_size = max_page_size

    async def get_total_count(self, since, process_all):
        return self._total_count

    async def fetch_jobs_batch_keyset(self, since, process_all, last_id, limit):
        remaining = sorted(self._jobs, key=lambda j: j.id)
        if last_id is not None:
            remaining = [j for j in remaining if j.id > last_id]
        effective = min(limit, self._max_page_size) if self._max_page_size else limit
        batch = remaining[:effective]
        self.pagination_calls.append(
            {
                "last_id": str(last_id) if last_id is not None else None,
                "limit": limit,
                "returned_count": len(batch),
                "returned_ids": [str(j.id) for j in batch],
            }
        )
        return list(batch)

    async def update_job_locations(self, updates):
        self.captured_updates.append(list(updates))
        for upd in updates:
            for job in self._jobs:
                if job.id == upd.job_id:
                    job.city = upd.city
                    job.state = upd.state
                    job.country = upd.country
                    break
        return len(updates)


@pytest.fixture
def fake_location_cache(monkeypatch: pytest.MonkeyPatch) -> FakeLocationCache:
    cache = FakeLocationCache()
    monkeypatch.setattr(parser_mod, "get_location_cache", Mock(return_value=cache))
    return cache


@pytest.fixture
def make_fake_job_repo():
    def _build(session=None) -> FakeCleanupJobRepo:
        return FakeCleanupJobRepo(session=session)

    return _build
