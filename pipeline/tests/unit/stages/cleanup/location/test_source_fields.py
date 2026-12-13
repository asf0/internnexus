"""Structured ATS location fields, as SmartRecruiters/Ashby/Recruitee/Workable send them."""

from __future__ import annotations

import pytest

from pipeline.stages.cleanup.location.source_fields import normalize_source_location


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        # SmartRecruiters: lower-case city, ISO code country.
        (("bangalore", None, "in"), ("Bangalore", None, "India")),
        (("NEW YORK", "NY", "US"), ("New York", "New York", "United States")),
        (("Atlanta", "GA", "us"), ("Atlanta", "Georgia", "United States")),
        (("Atlanta", "Georgia", "United States"), ("Atlanta", "Georgia", "United States")),
        (("Chennai", "TN", "in"), ("Chennai", "Tamil Nadu", "India")),
        (("st john's", "NL", "ca"), ("St John's", "Newfoundland and Labrador", "Canada")),
        # Recruitee: local-language country, region repeating the city.
        (("Utrecht", "Utrecht", "Nederland"), ("Utrecht", None, "Netherlands")),
        (("Le Puy-en-Velay", "Auvergne-Rhône-Alpes", "fr"), ("Le Puy-en-Velay", "Auvergne-Rhône-Alpes", "France")),
        # Another country's region code is not expanded to a US state.
        (("Perth", "WA", "au"), ("Perth", "WA", "Australia")),
        (("Lagos", "", "ng"), ("Lagos", None, "Nigeria")),
        # The SQL normalizer's rules apply here too, so it never rewrites these.
        (("Guwahati", "Assam", "in"), ("Guwahati", "Assam", "India")),
        (("New York", "NY", "us"), ("New York", "New York", "United States")),
        (("Delhi", None, "in"), ("Delhi", None, "India")),
    ],
)
def test_normalize_source_location(fields, expected) -> None:
    assert normalize_source_location(*fields) == expected


@pytest.mark.parametrize(
    "fields",
    [
        (None, None, "US"),  # Lever: country only, so cleanup parses the text instead
        ("Denver", "CO", None),  # no country
        ("Somewhere", "Else", "Atlantis"),  # unrecognised country
        ("  ", None, "US"),
        # Only the country survives cleaning: parse the text instead.
        ("Singapore", None, "sg"),
        ("Remote", None, "us"),
        ("UK", None, "UK"),
    ],
)
def test_unusable_fields_fall_back_to_parsing(fields) -> None:
    assert normalize_source_location(*fields) is None
