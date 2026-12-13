"""get_previous_successful_source_counts across a change in SYNC_SOURCES."""

from __future__ import annotations

import json
from typing import cast
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from pipeline.domain.sync_result import SYNC_SOURCES
from pipeline.repositories.sightings import get_previous_successful_source_counts


class _Result:
    def __init__(self, rows: list[str]) -> None:
        self._rows = rows

    def scalars(self) -> list[str]:
        return self._rows


class _Session:
    def __init__(self, rows: list[str]) -> None:
        self._rows = rows

    async def execute(self, _statement):
        return _Result(self._rows)


async def _counts(*payloads: dict) -> dict[str, int] | None:
    session = cast(AsyncSession, _Session([json.dumps(p) for p in payloads]))
    return await get_previous_successful_source_counts(session, exclude_sync_id=uuid4())


@pytest.mark.asyncio
async def test_run_recorded_before_new_sources_still_serves_as_baseline() -> None:
    legacy = {
        "source_counts": {"greenhouse": 900, "lever": 50, "ashby": 40},
        "source_complete": {"greenhouse": True, "lever": True, "ashby": True},
    }
    counts = await _counts(legacy)
    assert counts is not None
    assert counts["greenhouse"] == 900
    assert counts["smartrecruiters"] == 0
    assert set(counts) == set(SYNC_SOURCES)


@pytest.mark.asyncio
async def test_run_with_an_explicitly_incomplete_source_is_still_skipped() -> None:
    incomplete = {
        "source_counts": {"greenhouse": 1},
        "source_complete": {**dict.fromkeys(SYNC_SOURCES, True), "workable": False},
    }
    complete = {"source_counts": {"greenhouse": 7}, "source_complete": dict.fromkeys(SYNC_SOURCES, True)}
    counts = await _counts(incomplete, complete)
    assert counts is not None
    assert counts["greenhouse"] == 7
