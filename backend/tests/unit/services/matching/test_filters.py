from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from app.schemas.matching import MatchResult
from app.services.matching.filters import filter_matches


def test_search_matches_sanitized_description_html() -> None:
    match = MatchResult(
        job_id=uuid4(),
        score=0.8,
        match_percentage=80,
        title="Platform Engineer",
        company="Example Co",
        location="Remote",
        apply_url="https://example.com/apply",
        description_html="<p>Build reliable distributed systems.</p>",
        posted_at=datetime.now(timezone.utc),
    )

    assert filter_matches([match], search="distributed") == [match]


def _match(**overrides: object) -> MatchResult:
    fields: dict[str, object] = {
        "job_id": uuid4(),
        "score": 0.8,
        "match_percentage": 80,
        "title": "Platform Engineer",
        "company": "Example Co",
        "location": "Lisbon, Portugal",
        "apply_url": "https://example.com/apply",
        "description_html": "<p>Build things.</p>",
        "posted_at": datetime.now(timezone.utc),
    }
    fields.update(overrides)
    return MatchResult(**fields)  # type: ignore[arg-type]


def test_location_filter_matches_any_location_field_case_insensitively() -> None:
    lisbon = _match()
    berlin = _match(location="Berlin", city="Berlin", country="Germany")

    assert filter_matches([lisbon, berlin], location="PORTUGAL") == [lisbon]
    assert filter_matches([lisbon, berlin], location="nowhere|germany") == [berlin]
    # A value must not match across two different fields.
    assert filter_matches([berlin], location="BerlinGermany") == []


def test_location_filter_work_is_bounded_for_huge_value_lists() -> None:
    import time

    matches = [_match() for _ in range(1000)]
    started = time.perf_counter()
    filter_matches(matches, location="|".join(f"zq{index}" for index in range(5_000)))

    # Was ~1 s of event-loop time per request before values were capped.
    assert time.perf_counter() - started < 0.25


def test_job_type_and_work_mode_accept_the_spellings_the_site_sends() -> None:
    """Cached matches hold the database spelling; the UI sends the hyphenated one."""
    full = _match(job_type="full_time", work_mode="on_site")
    part = _match(job_type="part_time", work_mode="hybrid")
    bare = _match()
    matches = [full, part, bare]

    assert filter_matches(matches, job_type="full-time") == [full]
    assert filter_matches(matches, job_type="full_time|part-time") == [full, part]
    assert filter_matches(matches, work_mode="on-site") == [full]
    assert filter_matches(matches, work_mode="on_site") == [full]
    assert filter_matches(matches, job_type="contract") == []
    assert filter_matches(matches, job_type="", work_mode="|") == matches


def test_free_text_locations_beyond_the_limit_are_ignored_as_in_the_listing() -> None:
    places = [f"zq{index}" for index in range(12)]
    matches = [_match(location=place) for place in places]

    kept = filter_matches(matches, location="|".join(places))

    assert [match.location for match in kept] == places[:10]


def test_unrecognized_posted_within_applies_default_recency_window() -> None:
    from datetime import timedelta

    now = datetime.now(timezone.utc)
    recent = _match(title="Recent", posted_at=now - timedelta(days=5))
    stale = _match(title="Stale", posted_at=now - timedelta(days=200))

    for value in ("week", "invalid", "   ", None):
        assert filter_matches([recent, stale], posted_within=value) == [recent]

    assert filter_matches([recent, stale], posted_within="all") == [recent, stale]
