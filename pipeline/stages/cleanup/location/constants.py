"""Geographic constants for location parsing and cleanup.

Static lookup data lives in ``pipeline/stages/cleanup/location/data/location_constants.json`` so
it can be reviewed and extended without editing parser code. This module keeps
backward-compatible constant names for existing pipeline imports.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Final, Pattern

COUNTRY_UNITED_STATES: Final[str] = "United States"
COUNTRY_UNITED_KINGDOM: Final[str] = "United Kingdom"
COUNTRY_INDIA: Final[str] = "India"
COUNTRY_GERMANY: Final[str] = "Germany"
COUNTRY_FRANCE: Final[str] = "France"
COUNTRY_CANADA: Final[str] = "Canada"
COUNTRY_AUSTRALIA: Final[str] = "Australia"

_DATA_PATH = Path(__file__).with_name("data") / "location_constants.json"


@lru_cache(maxsize=1)
def _load_data() -> dict[str, Any]:
    with _DATA_PATH.open(encoding="utf-8") as f:
        return json.load(f)


def _required(name: str) -> Any:
    data = _load_data()
    if name not in data:
        raise KeyError(f"Missing location constant data key: {name}")
    return data[name]


def _frozenset(name: str) -> frozenset[str]:
    return frozenset(_required(name))


def _dict(name: str) -> dict[str, Any]:
    return dict(_required(name))


COUNTRIES: Final[frozenset[str]] = _frozenset("countries")
#: ISO 3166-1 alpha-2 code (upper case) -> canonical country name.
ISO2_COUNTRIES: Final[dict[str, str]] = _dict("iso2_countries")
#: Territories and countries missing from ``countries`` that ATS data uses.
EXTRA_COUNTRIES: Final[frozenset[str]] = frozenset(ISO2_COUNTRIES.values()) - COUNTRIES
#: Lower-case local-language names and variants -> canonical country name.
COUNTRY_NAME_ALIASES: Final[dict[str, str]] = _dict("country_name_aliases")
COUNTRIES_AS_CITIES: Final[frozenset[str]] = (
    frozenset(c.lower() for c in COUNTRIES) | _frozenset("countries_as_cities") | frozenset(COUNTRY_NAME_ALIASES)
)
US_STATE_TO_ABBR: Final[dict[str, str]] = _dict("us_state_to_abbr")
US_STATE_ABBREVIATIONS: Final[frozenset[str]] = frozenset(US_STATE_TO_ABBR.values())
US_STATES_FULL: Final[frozenset[str]] = frozenset(k.lower() for k in US_STATE_TO_ABBR)
STATES_AS_CITIES: Final[frozenset[str]] = _frozenset("states_as_cities")
CANADIAN_PROVINCE_ABBREVIATIONS: Final[dict[str, str]] = _dict("canadian_province_abbreviations")
CANADIAN_PROVINCES: Final[frozenset[str]] = frozenset(v.lower() for v in CANADIAN_PROVINCE_ABBREVIATIONS.values())
INDIAN_STATES: Final[frozenset[str]] = _frozenset("indian_states")
INDIAN_STATE_ABBR: Final[dict[str, str]] = _dict("indian_state_abbr")
AUSTRALIAN_STATES: Final[frozenset[str]] = _frozenset("australian_states")
GERMAN_STATES: Final[frozenset[str]] = _frozenset("german_states")
UK_REGIONS: Final[frozenset[str]] = _frozenset("uk_regions")
INVALID_CITY_PATTERN_STRINGS: Final[list[str]] = list(_required("invalid_city_pattern_strings"))
INVALID_CITY_PATTERNS: Final[list[Pattern[str]]] = [
    re.compile(pattern, re.IGNORECASE) for pattern in INVALID_CITY_PATTERN_STRINGS
]
#: A region code nothing expanded ("QLD", "BY", "US-TX"). It cannot show that a
#: city named after a region is a different place. Goa is a full name, not a code.
#: Used by Python and PostgreSQL.
STATE_CODE_PATTERN: Final[str] = "^(?!Goa$)([A-Za-z]{2}-)?[A-Za-z0-9]{1,3}$"
INVALID_STATES: Final[frozenset[str]] = _frozenset("invalid_states")
CITIES_AS_STATES: Final[frozenset[str]] = _frozenset("cities_as_states")
COUNTRIES_AS_STATES: Final[dict[str, str]] = _dict("countries_as_states")
STATE_MAPPINGS: Final[dict[str, str | None]] = _dict("state_mappings")
COUNTRY_ABBREV_FULL_MATCH: Final[dict[str, str]] = {
    code: ISO2_COUNTRIES.get(code.upper()) or COUNTRY_NAME_ALIASES[code]
    for code in _required("country_abbrev_full_match")
}
FRENCH_REGIONS: Final[frozenset[str]] = _frozenset("french_regions")
ITALIAN_REGIONS: Final[frozenset[str]] = _frozenset("italian_regions")
SPANISH_REGIONS: Final[frozenset[str]] = _frozenset("spanish_regions")
MEXICAN_STATES: Final[frozenset[str]] = _frozenset("mexican_states")
BRAZILIAN_STATES: Final[frozenset[str]] = _frozenset("brazilian_states")
SINGLE_PART_COUNTRY_NAMES: Final[frozenset[str]] = _frozenset("single_part_country_names")
MAJOR_CITY_STATE_NAMES: Final[frozenset[str]] = _frozenset("major_city_state_names")
#: Country names that are just as much the city, so they are kept as one.
CITY_STATE_NAMES: Final[frozenset[str]] = frozenset({"singapore"})

ABBR_TO_STATE: Final[dict[str, str]] = {
    **{abbr: state for state, abbr in US_STATE_TO_ABBR.items()},
    **CANADIAN_PROVINCE_ABBREVIATIONS,
}
US_CITIES: Final[frozenset[str]] = frozenset(_required("us_cities"))
INTERNATIONAL_CITIES: Final[dict[str, str]] = _dict("international_cities")
