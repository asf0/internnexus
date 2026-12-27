from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from pipeline.infra.lru import LRUDict
from pipeline.stages.cleanup.loop import _cleanup_record, run_cleanup_loop


def _job(source: str, location: str, city=None, state=None, country=None):
    return SimpleNamespace(id=uuid4(), source=source, location=location, city=city, state=state, country=country)


def test_ats_location_is_not_reparsed() -> None:
    # A SmartRecruiters job whose fields came from the ATS: a --all re-parse
    # must leave them alone.
    job = _job("smartrecruiters", "Chicago, IL", city="Chicago", state="Illinois", country="United States")

    assert _cleanup_record(job, {}) is None


@pytest.mark.parametrize(
    "job",
    [
        # Same source, no fields yet: parsed as usual.
        _job("smartrecruiters", "Chicago, IL"),
        # A source without structured locations is always parsed.
        _job("greenhouse", "Chicago, IL", city="Chicago", state="Illinois", country="Israel"),
    ],
)
def test_other_jobs_are_parsed(job) -> None:
    record = _cleanup_record(job, {})

    assert record is not None
    assert (record.city, record.state, record.country) == ("Chicago", "Illinois", "United States")


@pytest.mark.asyncio
async def test_run_cleanup_loop_clamps_fetch_limit_and_respects_zero_limit(
    fake_location_cache, make_fake_job_repo
) -> None:
    jobs = [_job("greenhouse", f"City{i}, CA") for i in range(5)]
    repo = make_fake_job_repo()
    repo.load(jobs, total_count=5)

    async def _emit(records):
        return len(records)

    zero_stats = await run_cleanup_loop(
        repo=repo,
        since=None,
        process_all=True,
        chunk_size=5000,
        location_cache=LRUDict(max_size=100),
        emit=_emit,
        limit=0,
    )
    assert zero_stats.processed == 0
    assert repo.pagination_calls == []

    one_stats = await run_cleanup_loop(
        repo=repo,
        since=None,
        process_all=True,
        chunk_size=5000,
        location_cache=LRUDict(max_size=100),
        emit=_emit,
        limit=2,
    )
    assert one_stats.processed == 2
    assert [call["limit"] for call in repo.pagination_calls] == [2]
