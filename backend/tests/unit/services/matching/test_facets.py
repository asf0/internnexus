"""Unit tests for resume-match facet calculation and location hierarchy."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from app.schemas.matching import MatchResult
from app.services.matching.facets import build_location_hierarchy, calculate_facets


def _match(**overrides: object) -> MatchResult:
    fields: dict[str, object] = {
        "job_id": uuid4(),
        "score": 0.85,
        "match_percentage": 85,
        "title": "Software Intern",
        "company": "Acme",
        "location": "London, United Kingdom",
        "city": None,
        "state": None,
        "country": None,
        "apply_url": "https://example.com/apply",
        "description_html": "<p>Build software.</p>",
        "posted_at": datetime.now(timezone.utc),
    }
    fields.update(overrides)
    return MatchResult(**fields)  # type: ignore[arg-type]


def test_build_location_hierarchy_preserves_stateless_cities() -> None:
    matches = [
        _match(country="United Kingdom", state=None, city="London"),
        _match(country="United Kingdom", state=None, city="London"),
        _match(country="United Kingdom", state=None, city="Manchester"),
        _match(country="Singapore", state=None, city="Singapore"),
    ]

    facets = calculate_facets(matches)
    by_country = {item.value: item for item in facets.locations}

    uk = by_country["United Kingdom"]
    assert uk.count == 3
    assert uk.children is not None
    assert [(c.value, c.count, c.type, c.state) for c in uk.children] == [
        ("London", 2, "city", None),
        ("Manchester", 1, "city", None),
    ]

    sg = by_country["Singapore"]
    assert sg.children is not None
    assert [(c.value, c.count, c.type, c.state) for c in sg.children] == [
        ("Singapore", 1, "city", None),
    ]


def test_build_location_hierarchy_handles_mixed_stateful_and_stateless_cities() -> None:
    matches = [
        _match(country="United Kingdom", state="England", city="Bristol"),
        _match(country="United Kingdom", state=None, city="London"),
        _match(country="Germany", state=None, city=None),
    ]

    hierarchy = build_location_hierarchy(matches)
    by_country = {item.value: item for item in hierarchy}

    uk = by_country["United Kingdom"]
    assert uk.count == 2
    assert uk.children is not None
    assert [(c.type, c.value, c.count) for c in uk.children] == [
        ("state", "England", 1),
        ("city", "London", 1),
    ]
    assert uk.children[0].children is not None
    assert [(c.type, c.value, c.state) for c in uk.children[0].children] == [
        ("city", "Bristol", "England"),
    ]
    assert by_country["Germany"].children is None


def test_build_location_hierarchy_empty_matches() -> None:
    assert build_location_hierarchy([]) == []
