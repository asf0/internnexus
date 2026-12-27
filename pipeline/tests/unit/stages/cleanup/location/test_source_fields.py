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
        # A city named after a state or country is kept when the state says where it is.
        (("Surrey", "BC", "ca"), ("Surrey", "British Columbia", "Canada")),
        (("Victoria", "BC", "ca"), ("Victoria", "British Columbia", "Canada")),
        (("Kent", "WA", "us"), ("Kent", "Washington", "United States")),
        (("Ontario", "CA", "us"), ("Ontario", "California", "United States")),
        (("Lebanon", "NH", "us"), ("Lebanon", "New Hampshire", "United States")),
        (("Peru", "IN", "us"), ("Peru", "Indiana", "United States")),
        # ...and dropped when it only repeats the state or the country.
        (("Ontario", "ON", "ca"), (None, "Ontario", "Canada")),
        (("Bavaria", "Bayern", "de"), (None, "Bavaria", "Germany")),
        (("India", "KA", "in"), (None, "Karnataka", "India")),
        (("USA", "CA", "us"), (None, "California", "United States")),
        (("Asia", "CA", "us"), (None, "California", "United States")),
        # An unexpanded region code says nothing about the city being another place.
        (("Queensland", "QLD", "au"), (None, "QLD", "Australia")),
        (("Bavaria", "BY", "de"), (None, "BY", "Germany")),
        (("Texas", "US-TX", "us"), (None, "Us-Tx", "United States")),
        # ...nor does the same region in another spelling.
        (("Lombardy", "Lombardia", "it"), (None, "Lombardy", "Italy")),
        (("Catalonia", "Cataluña", "es"), (None, "Catalonia", "Spain")),
        (("Hesse", "Hessen", "de"), (None, "Hesse", "Germany")),
        (("Ile-de-France", "Île-de-France", "fr"), (None, "Ile-de-France", "France")),
        (("Texas", "Texas (TX)", "us"), (None, "Texas", "United States")),
        # All-caps and lowercase parenthetical state codes are still stripped after _clean() (B-0165).
        (("Austin", "TEXAS (TX)", "US"), ("Austin", "Texas", "United States")),
        (("Austin", "texas (tx)", "US"), ("Austin", "Texas", "United States")),
        # Regions normalized to None via state_mappings agree between source_fields and parser (B-0158).
        (("London", "Greater London", "UK"), ("London", None, "United Kingdom")),
        (("New Delhi", "Delhi", "India"), ("New Delhi", None, "India")),
        # Singapore is a city as well as a country.
        (("Singapore", None, "sg"), ("Singapore", None, "Singapore")),
        (("Singapore", "Singapore", "sg"), ("Singapore", None, "Singapore")),
        (("Central Islip", "NY", "us"), ("Central Islip", "New York", "United States")),
        (("Greater Noida", "UP", "in"), ("Greater Noida", "Uttar Pradesh", "India")),
        (("Anyang", None, "kr"), ("Anyang", None, "South Korea")),
        (("Milano", "MI", "it"), ("Milano", "MI", "Italy")),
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
        ("Luxembourg", None, "lu"),
        ("Remote", None, "us"),
        ("UK", None, "UK"),
        # A state or county name without a state to tell it apart.
        ("Ontario", None, "ca"),
        ("Kent", None, "gb"),
    ],
)
def test_unusable_fields_fall_back_to_parsing(fields) -> None:
    assert normalize_source_location(*fields) is None
