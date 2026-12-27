"""Region pairs and city names that share a name with a region or country."""

from __future__ import annotations

import pytest
from pipeline.stages.cleanup.location.normalize import normalize_location


@pytest.mark.parametrize(
    ("location", "expected"),
    [
        # Regions whose country is not inferable are not two US states.
        ("Vlaanderen, Wallonie", (None, None, None)),
        # Italian region pairs infer Italy (B-0167).
        ("Puglia, Lombardia", (None, None, "Italy")),
        ("Lombardia, Sicilia", (None, None, "Italy")),
        ("California, Texas", (None, None, "United States")),
        # Recognized sub-national regions from UK/FR/IT/ES/MX/BR infer their countries (B-0160, B-0167).
        ("Lombardy", (None, "Lombardy", "Italy")),
        ("Bergamo, Lombardy", ("Bergamo", "Lombardy", "Italy")),
        ("Andalusia", (None, "Andalusia", "Spain")),
        ("Caen, Normandy", ("Caen", "Normandy", "France")),
        ("Paris, Ile-de-France", ("Paris", "Ile-de-France", "France")),
        # Multi-word cities ending in two-letter words are not truncated (B-0162).
        ("Santa Fe", ("Santa Fe", None, None)),
        ("Xi An", ("Xi An", None, None)),
        # 3-part New York City strings preserve state='New York' (B-0163).
        ("New York, NY, USA", ("New York", "New York", "United States")),
        ("New York, NY, United States", ("New York", "New York", "United States")),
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
