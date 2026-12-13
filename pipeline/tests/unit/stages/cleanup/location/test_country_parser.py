"""Direct unit tests for country extraction and normalization helpers."""

from __future__ import annotations

import pytest

from pipeline.stages.cleanup.location.country_parser import (
    _strip_region_codes,
    canonical_country,
    country_from_part,
    extract_country_from_text,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Canada", "Canada"),
        ("DE", "Germany"),
        ("Berlin, DE", "Germany"),
        ("Turkiye", "Turkey"),
        ("Czech Republic", "Czechia"),
        ("UAE", "United Arab Emirates"),
        ("Germany, EMEA", "Germany"),
        ("Atlantis", None),
        ("beginning", None),
        ("cAnAdA", "Canada"),
        ("US", "United States"),
        ("GB", "United Kingdom"),
        ("USA", "United States"),
        ("UK", "United Kingdom"),
    ],
)
def test_extract_country_from_text(text: str, expected: str | None) -> None:
    assert extract_country_from_text(text) == expected


@pytest.mark.parametrize("region_code", ["EMEA", "APAC", "AMER", "LATAM"])
def test_strip_region_codes(region_code: str) -> None:
    assert _strip_region_codes(f"Germany, {region_code}") == "Germany"


def test_strip_region_codes_leaves_text_without_suffix() -> None:
    assert _strip_region_codes("Germany") == "Germany"


def test_strip_region_codes_removes_only_final_suffix() -> None:
    assert _strip_region_codes("Germany, EMEA, APAC") == "Germany, EMEA"


def test_strip_region_codes_accepts_empty_text() -> None:
    assert _strip_region_codes("") == ""


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("us", "United States"),
        ("DE", "Germany"),
        ("Nederland", "Netherlands"),
        ("Czech Republic", "Czechia"),
        ("Hong Kong SAR", "Hong Kong"),
        ("Georgia", "Georgia"),
        ("XX", None),
        ("", None),
        (None, None),
    ],
)
def test_canonical_country(value, expected) -> None:
    assert canonical_country(value) == expected


def test_canonical_country_without_codes() -> None:
    assert canonical_country("IN", allow_iso2=False) is None


@pytest.mark.parametrize(
    ("part", "city", "expected"),
    [
        ("IL", "Chicago", None),
        ("IN", "Indianapolis", None),
        ("IN", "Bangalore", "India"),
        ("DE", "Berlin", "Germany"),
        ("FR", "Paris", "France"),
        ("UK", "London", "United Kingdom"),
        ("Bulgaria", "Sofia", "Bulgaria"),
    ],
)
def test_country_from_part(part: str, city: str, expected: str | None) -> None:
    assert country_from_part(part, city) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Lebanon, NH", None),
        ("Panama City, FL", None),
        ("Albuquerque, New Mexico", None),
        ("Sydney, New South Wales, Australia", "Australia"),
        ("Atlanta, Georgia", None),
        ("US Remote", "United States"),
        ("Join us remotely", None),
        ("Equatorial Guinea", "Equatorial Guinea"),
    ],
)
def test_extract_country_guards(text: str, expected: str | None) -> None:
    assert extract_country_from_text(text) == expected
