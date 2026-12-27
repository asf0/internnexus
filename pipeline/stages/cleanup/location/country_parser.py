"""Country extraction from free-text location strings and structured fields."""

from __future__ import annotations

import re

from pipeline.stages.cleanup.location._patterns import _REGION_CODE_PATTERN
from pipeline.stages.cleanup.location.city_parser import infer_country_from_city, is_country_or_state_name
from pipeline.stages.cleanup.location.state_parser import extract_state, infer_country_from_state
from pipeline.stages.cleanup.location.constants import (
    CANADIAN_PROVINCE_ABBREVIATIONS,
    COUNTRIES,
    COUNTRY_ABBREV_FULL_MATCH,
    COUNTRY_NAME_ALIASES,
    COUNTRY_UNITED_STATES,
    EXTRA_COUNTRIES,
    INVALID_CITY_PATTERNS,
    ISO2_COUNTRIES,
    STATE_CODE_PATTERN,
    US_STATE_ABBREVIATIONS,
)

#: Lower-case country name or alias -> canonical country name. Includes the
#: ~200 countries and territories, their common variants and local-language
#: names ("Nederland", "Deutschland"), so a trailing country is never missed
#: just because it was absent from a hand-picked pattern list.
_COUNTRY_NAMES: dict[str, str] = {
    **{name.lower(): name for name in COUNTRIES | EXTRA_COUNTRIES},
    **COUNTRY_NAME_ALIASES,
    # Superseded names in ``countries`` resolve to the current one.
    "czech republic": "Czechia",
    "macedonia": "North Macedonia",
    "swaziland": "Eswatini",
}

#: Names that are also a US state ("Atlanta, Georgia"). They are left to the
#: state parser, which already resolves them, rather than read as a country.
_STATE_HOMONYMS = frozenset({"georgia"})

#: Sub-national names containing a country name ("New Mexico", "New South
#: Wales", "New Jersey"); removed before searching so they cannot match it.
_REGIONS_CONTAINING_COUNTRY = re.compile(r"\b(?:new mexico|new south wales|new jersey|new england)\b")

#: Country names searched for anywhere in the non-city part of a string,
#: longest first so "Equatorial Guinea" wins over "Guinea".
_SEARCHABLE_NAMES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])"), country)
    for name, country in sorted(_COUNTRY_NAMES.items(), key=lambda item: -len(item[0]))
    if len(name) > 3 and name not in _STATE_HOMONYMS and name != "jersey" and name != "america"
]

#: Upper-case tokens reliable enough to search for anywhere ("US Remote").
#: Case-sensitive so English words such as "us" never match.
_UPPERCASE_CODES = re.compile(r"\b(USA|US|UK|UAE)\b")

#: Two-letter codes that are also a sub-national abbreviation: IN is Indiana
#: as well as India, DE Delaware as well as Germany, CA California as well as
#: Canada, NL Newfoundland as well as the Netherlands, SA South Australia as
#: well as Saudi Arabia.
_REGION_CODES = US_STATE_ABBREVIATIONS | frozenset(CANADIAN_PROVINCE_ABBREVIATIONS) | {"SA"}


def _strip_region_codes(text: str) -> str:
    """Strip region codes like EMEA, AMER, APAC from end of text."""
    return _REGION_CODE_PATTERN.sub("", text).strip()


def _strip_parenthetical(text: str) -> str:
    return re.sub(r"\s*\([^)]*\)", "", text).strip()


def canonical_country(value: str | None, *, allow_iso2: bool = True) -> str | None:
    """Resolve a structured country value to its canonical name.

    Accepts English or local-language names, common variants and, when
    ``allow_iso2``, ISO 3166-1 alpha-2 codes in any case ("us", "DE").
    Returns ``None`` for anything it does not recognise.
    """
    if not value:
        return None
    text = value.strip()
    if len(text) == 2 and text.isalpha():
        if allow_iso2 and text.upper() in ISO2_COUNTRIES:
            return ISO2_COUNTRIES[text.upper()]
        # Two-letter aliases that are not ISO codes ("UK").
        return _COUNTRY_NAMES.get(text.lower()) if text.lower() in COUNTRY_NAME_ALIASES else None
    return _COUNTRY_NAMES.get(text.lower())


_STATE_CODE_RE = re.compile(STATE_CODE_PATTERN)


def is_state_named_city(city: str, state: str | None, country: str | None) -> bool:
    """Whether a city named after a state or country is a distinct city under ``state``.

    "Washington, DC", "Victoria, British Columbia" and "Peru, Indiana" name a
    city: the explicit full state name is a different place from the one the
    city is named after. An unexpanded region code ("QLD", "US-TX") cannot
    prove that, and "Italy, Lombardy" repeats the location's own country.
    """
    if not state:
        return False
    city_clean = city.strip()
    if (
        city_clean.lower() == state.lower()
        or _STATE_CODE_RE.match(state) is not None
        or not is_country_or_state_name(city_clean)
    ):
        return False
    if any(pattern.search(city_clean) for pattern in INVALID_CITY_PATTERNS):
        return False
    named_country = canonical_country(city_clean, allow_iso2=False)
    return named_country is None or named_country not in (country, infer_country_from_state(state))


def _trailing_code_country(code: str, city: str | None) -> str | None:
    """Country for a trailing two-letter code, or ``None`` if it is a state.

    An ambiguous code ("Indianapolis, IN") is a country only when the city
    is known to be in that country ("Bangalore, IN", "Berlin, DE").
    """
    upper = code.upper()
    country = ISO2_COUNTRIES.get(upper) or _COUNTRY_NAMES.get(code.lower())
    if country is None or upper not in _REGION_CODES:
        return country
    return country if city and infer_country_from_city(city) == country else None


def country_from_part(part: str, city: str | None) -> str | None:
    """Country named by one comma part of a location whose city is ``city``.

    Unlike :func:`extract_country_from_text` on the bare part, a two-letter
    code is read as a state or province unless the city says otherwise, so
    "Chicago, IL" is not Israel and "Indianapolis, IN" is not India.
    """
    cleaned = _strip_parenthetical(_strip_region_codes(part))
    if len(cleaned) == 2 and cleaned.isalpha():
        return _trailing_code_country(cleaned, city)
    return extract_country_from_text(cleaned)


def extract_country_from_text(text: str) -> str | None:
    """Extract the country from a free-text location string.

    Resolution order:
    1. The whole string is a country, alias or curated code ("DE", "Nederland").
    2. The last comma part is a country name, or an ISO code that is not
       better read as a state or province (see ``_trailing_code_country``).
    3. A country name anywhere outside the first comma part (the city), so a
       city named after a country ("Lebanon, NH", "Mexico City") cannot
       decide the country by itself.
    4. Upper-case ``US``/``USA``/``UK``/``UAE`` tokens ("US Remote").
    """
    if not text:
        return None

    text = _strip_region_codes(text)
    text_lower = text.lower().strip()

    if text_lower in COUNTRY_ABBREV_FULL_MATCH:
        return COUNTRY_ABBREV_FULL_MATCH[text_lower]
    if text_lower not in _STATE_HOMONYMS and text_lower in _COUNTRY_NAMES:
        return _COUNTRY_NAMES[text_lower]

    # "U.S" or "U.S." within text (e.g., "Palo Alto, CA, U.S")
    if re.search(r"\bu\.s\.?(?:a\.?)?(?!\w)", text_lower):
        return COUNTRY_UNITED_STATES

    parts = [part.strip() for part in text.split(",") if part.strip()]
    if len(parts) > 1:
        last = _strip_parenthetical(parts[-1])
        last_lower = last.lower()
        if last_lower not in _STATE_HOMONYMS and last_lower in _COUNTRY_NAMES:
            return _COUNTRY_NAMES[last_lower]
        if len(last) == 2 and last.isalpha():
            code_country = _trailing_code_country(last, parts[0])
            if code_country:
                return code_country

    haystack = ", ".join(parts[1:]).lower() if len(parts) > 1 else text_lower
    haystack = _REGIONS_CONTAINING_COUNTRY.sub(" ", haystack)
    for pattern, country in _SEARCHABLE_NAMES:
        if pattern.search(haystack):
            return country

    match = _UPPERCASE_CODES.search(text)
    if match:
        return _COUNTRY_NAMES[match.group(1).lower()]

    if len(parts) > 1:
        return _leading_country(parts)

    return None


def _leading_country(parts: list[str]) -> str | None:
    """Country written first ("Japan, Tokyo"), unless a later state disagrees.

    "Lebanon, NH" stays a US town: New Hampshire is not in Lebanon.
    """
    first = _strip_parenthetical(parts[0]).lower()
    if first in _STATE_HOMONYMS or first not in _COUNTRY_NAMES:
        return None
    country = _COUNTRY_NAMES[first]
    for part in parts[1:]:
        state = extract_state(part)
        if state and infer_country_from_state(state) not in (None, country):
            return None
    return country
