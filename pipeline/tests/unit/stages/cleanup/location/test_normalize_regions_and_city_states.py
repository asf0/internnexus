"""Region pairs and city names that share a name with a region or country."""

from __future__ import annotations

import pytest
from pipeline.stages.cleanup.location.normalize import normalize_location


@pytest.mark.parametrize(
    ("location", "expected"),
    [
        # Regions whose country is not inferable are not two US states.
        ("Vlaanderen, Wallonie", (None, None, None)),
        ("Puglia, Lombardia", (None, None, None)),
        ("Lombardia, Sicilia", (None, None, None)),
        ("California, Texas", (None, None, "United States")),
        # Quebec City by its French name; the province still parses.
        ("Québec, Canada", ("Québec", None, "Canada")),
        ("Québec", ("Québec", None, "Canada")),
        ("Montréal, Québec", ("Montréal", "Quebec", "Canada")),
        # A city state is never a city of the next country named.
        ("Singapore, Malaysia", ("Singapore", None, "Singapore")),
        ("Singapore, India", ("Singapore", None, "Singapore")),
    ],
)
def test_place(location: str, expected: tuple[str | None, str | None, str | None]) -> None:
    result = normalize_location(location)
    assert (result["city"], result["state"], result["country"]) == expected
