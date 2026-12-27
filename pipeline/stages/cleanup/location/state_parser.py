"""State / province extraction and normalization."""

from __future__ import annotations

from pipeline.stages.cleanup.location._patterns import _STATE_ABBR_PATTERN
from pipeline.stages.cleanup.location.city_parser import _strip_zip_code
from pipeline.stages.cleanup.location.constants import (
    ABBR_TO_STATE,
    AUSTRALIAN_STATES,
    BRAZILIAN_STATES,
    CANADIAN_PROVINCES,
    CITIES_AS_STATES,
    COUNTRIES,
    COUNTRIES_AS_STATES,
    COUNTRY_AUSTRALIA,
    COUNTRY_CANADA,
    COUNTRY_FRANCE,
    COUNTRY_GERMANY,
    COUNTRY_INDIA,
    COUNTRY_UNITED_KINGDOM,
    COUNTRY_UNITED_STATES,
    EXTRA_COUNTRIES,
    FRENCH_REGIONS,
    GERMAN_STATES,
    INDIAN_STATE_ABBR,
    INDIAN_STATES,
    INVALID_STATES,
    ITALIAN_REGIONS,
    MEXICAN_STATES,
    SPANISH_REGIONS,
    STATE_MAPPINGS,
    UK_REGIONS,
    US_STATES_FULL,
)

_COUNTRY_STATE_BLOCKLIST: frozenset[str] = COUNTRIES | EXTRA_COUNTRIES | frozenset(COUNTRIES_AS_STATES)
_NULL_STATES: frozenset[str] = frozenset(COUNTRIES_AS_STATES) | CITIES_AS_STATES | INVALID_STATES

_STATE_TO_COUNTRY: dict[str, str] = {
    **{state: COUNTRY_CANADA for state in CANADIAN_PROVINCES},
    **{state: COUNTRY_UNITED_STATES for state in US_STATES_FULL},
    **{state: COUNTRY_INDIA for state in INDIAN_STATES},
    **{state: COUNTRY_AUSTRALIA for state in AUSTRALIAN_STATES},
    **{state: COUNTRY_GERMANY for state in GERMAN_STATES},
    **{state: COUNTRY_UNITED_KINGDOM for state in UK_REGIONS},
    **{state: COUNTRY_FRANCE for state in FRENCH_REGIONS},
    **{state: "Italy" for state in ITALIAN_REGIONS},
    **{state: "Spain" for state in SPANISH_REGIONS},
    **{state: "Mexico" for state in MEXICAN_STATES},
    **{state: "Brazil" for state in BRAZILIAN_STATES},
}


#: Countries whose two-letter region codes can be expanded. Other countries'
#: codes ("WA" in Australia, "MI" in Italy) must not become US states.
_ABBREVIATION_COUNTRIES = frozenset({COUNTRY_UNITED_STATES, COUNTRY_CANADA, COUNTRY_INDIA})


def expand_state_abbreviation(state_abbr: str, country_hint: str | None = None) -> str | None:
    """Expand state abbreviation based on country context.

    Args:
        state_abbr: Two-letter state abbreviation (e.g., "TN", "KA")
        country_hint: Country the location is known to be in, if any.
                     If India, uses Indian state abbreviations.
                     If None, the United States or Canada, uses US/Canadian
                     abbreviations (no code belongs to both, so a hint of one
                     does not rule out the other's).
                     Any other country's codes are not expanded.

    Returns:
        Full state name or None if not found.
    """
    if country_hint is not None and country_hint not in _ABBREVIATION_COUNTRIES:
        return None

    abbr_upper = state_abbr.upper()

    if country_hint == COUNTRY_INDIA:
        return INDIAN_STATE_ABBR.get(abbr_upper)

    return ABBR_TO_STATE.get(abbr_upper)


def _lookup_special_state_mapping(text_clean: str) -> str | None:
    """Check special state mappings, guarding against country names."""
    if text_clean not in STATE_MAPPINGS:
        return None
    mapped = STATE_MAPPINGS[text_clean]
    if mapped is None or mapped in _COUNTRY_STATE_BLOCKLIST:
        return None
    return mapped


def _lookup_state_abbreviation(text_clean: str, country_hint: str | None) -> str | None:
    """Match two-letter uppercase abbreviation and expand it."""
    match = _STATE_ABBR_PATTERN.search(text_clean)
    if not match:
        return None
    state_abbr = match.group(1)
    return expand_state_abbreviation(state_abbr, country_hint)


def _match_full_state_name(text_clean: str) -> str | None:
    """Match text against known full state/province/region names."""
    if not text_clean or len(text_clean) <= 2:
        return None

    if text_clean.lower() in _STATE_TO_COUNTRY:
        return text_clean.title()
    return None


def extract_state(text: str, country_hint: str | None = None) -> str | None:
    """Extract state from text using pre-compiled patterns and known state names.

    Note: This function extracts geographic regions that are sub-national (states, provinces).
    Countries like "UK", "Germany", etc. should NOT be extracted as states - they are countries.

    Args:
        text: Text to extract state from.
        country_hint: Optional country name to resolve ambiguous abbreviations.
    """
    if not text:
        return None

    text_clean = _strip_zip_code(text)

    mapped = _lookup_special_state_mapping(text_clean)
    if mapped is not None:
        return mapped

    abbreviated = _lookup_state_abbreviation(text_clean, country_hint)
    if abbreviated is not None:
        return abbreviated

    return _match_full_state_name(text_clean)


def infer_country_from_state(state: str | None) -> str | None:
    """Infer country from state/province name."""
    if not state:
        return None
    return _STATE_TO_COUNTRY.get(state.lower())


def normalize_state_name(state: str | None) -> str | None:
    """Normalize state name by fixing variations and accents.

    This ensures consistent state naming across the database.
    """
    if not state:
        return state

    # Strip whitespace
    state = state.strip()

    if state in _NULL_STATES:
        return None

    # Check for exact matches in mapping
    if state in STATE_MAPPINGS:
        return STATE_MAPPINGS[state]

    return state
