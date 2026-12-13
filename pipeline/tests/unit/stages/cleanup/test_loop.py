from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from pipeline.stages.cleanup.loop import _cleanup_record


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
