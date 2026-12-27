"""Top-level location normalization orchestration.

``normalize_location`` splits input into city, state, country, and remote
metadata while delegating focused parsing to the country, state, and city
modules.
"""

from __future__ import annotations

import re
from typing import Any

from pipeline.stages.cleanup.location._patterns import (
    _MULTI_LOC_DELIMITERS,
    _REMOTE_PATTERNS,
)
from pipeline.stages.cleanup.location.city_parser import (
    clean_city_name,
    extract_city_before_state,
    extract_city_from_street_address,
    infer_country_from_city,
    is_country_or_state_name,
    is_fake_city,
    is_street_address,
)
from pipeline.stages.cleanup.location.constants import (
    CITY_STATE_NAMES,
    COUNTRY_INDIA,
    INVALID_CITY_PATTERNS,
    ISO2_COUNTRIES,
    SINGLE_PART_COUNTRY_NAMES,
)
from pipeline.stages.cleanup.location.country_parser import (
    canonical_country,
    country_from_part,
    extract_country_from_text,
)
from pipeline.stages.cleanup.location.state_parser import (
    expand_state_abbreviation,
    extract_state,
    infer_country_from_state,
    normalize_state_name,
)


def is_remote_pattern(location: str) -> bool:
    """Check if location is a remote pattern using pre-compiled patterns."""
    location_lower = location.lower().strip()

    for pattern in _REMOTE_PATTERNS:
        if pattern.search(location_lower):
            return True
    return False


def _segments(location: str) -> list[str]:
    """Split a multi-location string ("A, NY; B, CA") into its non-empty parts."""
    return [segment.strip() for segment in _MULTI_LOC_DELIMITERS.split(location) if segment.strip()]


def _names_a_place(segment: str) -> bool:
    """Whether a segment is more than a work arrangement ("Hybrid", "Remote - US")."""
    return segment.lower() not in _ARRANGEMENT_PART_WORDS and not is_remote_pattern(segment)


def _has_remote_segment(location: str) -> bool:
    """Whether one of several listed locations is remote ("London; Remote")."""
    segments = _segments(location)
    return len(segments) > 1 and any(is_remote_pattern(segment) for segment in segments)


def _remote_segment_country(location: str) -> str | None:
    """Country of the only remote segment ("Hybrid; Remote - US"); several may disagree."""
    remote = [segment for segment in _segments(location) if is_remote_pattern(segment)]
    return extract_country_from_text(remote[0]) if len(remote) == 1 else None


def has_multiple_remote_locations(location: str) -> bool:
    """Whether a multi-location string is remote and names no place ("Remote; Remote - US")."""
    return _has_remote_segment(location) and not any(_names_a_place(segment) for segment in _segments(location))


def _build_empty_result(location: str | None) -> dict[str, Any]:
    """Return the default result dict for normalize_location."""
    return {
        "full": location,
        "city": None,
        "state": None,
        "country": None,
        "all_cities": None,
        "is_remote": False,
        "is_multi_location": False,
    }


def _detect_remote(location_clean: str, location_lower: str) -> dict[str, Any] | None:
    """Detect remote-only and remote-with-country location forms."""
    if has_multiple_remote_locations(location_clean):
        return {"country": _remote_segment_country(location_clean), "is_remote": True, "is_multi_location": True}
    if _has_remote_segment(location_clean):
        # "Remote - US; New York, NY": the place beside the remote segment is parsed.
        return None
    if location_lower == "remote":
        return {"is_remote": True}
    if location_lower.startswith("remote") and is_remote_pattern(location_clean):
        return {"country": extract_country_from_text(location_clean), "is_remote": True}
    return None


#: Parts that describe the work arrangement or the job rather than a place.
#: These set ``is_remote`` (hybrid included, as before); the other words do not.
_REMOTE_PART_WORDS = frozenset(
    {"remote", "hybrid", "virtual", "work from home", "wfh", "telecommute", "telecommuting"}
)
_OFFICE_PART_WORDS = frozenset(
    {"on site", "on-site", "onsite", "in office", "in-office", "office", "headquarters", "hq", "head office"}
)
_EMPLOYMENT_PART_WORDS = frozenset(
    {"full-time", "full time", "fulltime", "part-time", "part time", "parttime"}
    | {"permanent", "contract", "contractor", "temporary", "freelance", "seasonal"}
)
_ARRANGEMENT_PART_WORDS = _REMOTE_PART_WORDS | _OFFICE_PART_WORDS | _EMPLOYMENT_PART_WORDS
#: "(Hybrid)", "(Remote)", "(On-site)" anywhere, and a leading "Hybrid - ".
_ARRANGEMENT_DECORATION = re.compile(
    r"\s*\((?:remote|hybrid|on[\s-]?site|in[\s-]office|office)[^)]*\)"
    r"|^(?:hybrid|on[\s-]?site|in[\s-]office)\s*[-–:]\s*",
    re.IGNORECASE,
)


def first_location(location: str) -> str:
    """The first place of a multi-location string ("A, NY; B, CA" -> "A, NY").

    Segments that only name the work arrangement ("Hybrid | London",
    "Remote - US; New York, NY") are skipped; if every segment does, the first
    one is returned.
    """
    segments = _segments(location)
    if len(segments) > 1:
        for segment in segments:
            if _names_a_place(segment):
                return segment
    return segments[0] if segments else location.strip()


def _split_and_clean_parts(location_clean: str) -> tuple[list[str], bool]:
    """Split by comma and drop parts naming the work arrangement, not a place."""
    location_clean = _ARRANGEMENT_DECORATION.sub("", location_clean).strip()
    parts = [p.strip() for p in location_clean.split(",")]
    parts = [p for p in parts if p]

    is_remote_job = False
    while parts and parts[-1].lower() in _ARRANGEMENT_PART_WORDS:
        is_remote_job = is_remote_job or parts[-1].lower() in _REMOTE_PART_WORDS
        parts = parts[:-1]
    while parts and parts[0].lower() in _ARRANGEMENT_PART_WORDS:
        is_remote_job = is_remote_job or parts[0].lower() in _REMOTE_PART_WORDS
        parts = parts[1:]

    return parts, is_remote_job


def _parse_one_part(first_part: str, country: str | None) -> tuple[str | None, str | None, str | None]:
    """Parse a single-part location into city/state/country."""
    city: str | None = None
    state: str | None = None

    if is_street_address(first_part):
        city = extract_city_from_street_address(first_part)
        if not city:
            city = extract_city_before_state(first_part)
        return city, extract_state(first_part, country), country

    if is_fake_city(first_part):
        return None, None, country

    potential_country = extract_country_from_text(first_part)
    if potential_country and first_part.lower() in SINGLE_PART_COUNTRY_NAMES:
        return None, None, potential_country

    city_state = _split_city_state(first_part)
    if city_state:
        potential_city, state_abbr = city_state
        if not is_fake_city(potential_city):
            if country and ISO2_COUNTRIES.get(state_abbr.upper()) == country:
                # "Berlin Germany DE": the code repeats the country.
                return potential_city, None, country
            if country and infer_country_from_city(potential_city.rsplit(maxsplit=1)[0]) == country:
                # "Perth Australia WA": the country follows one of its cities.
                return potential_city, expand_state_abbreviation(state_abbr, country), country
            # Any other country found here is part of the city's name ("Lebanon NH").
            expanded = expand_state_abbreviation(state_abbr, _guessed_state_hint(potential_city))
            if expanded is not None:
                resolved_country = (infer_country_from_state(expanded) or country) if country else country
                return potential_city, expanded, resolved_country

    inferred_country = infer_country_from_city(first_part)
    if inferred_country:
        return first_part, None, inferred_country

    state = extract_state(first_part, country)
    if state or extract_state(first_part):
        # The second test catches a code of another country ("Perth WA Australia"):
        # no state, but the text is not a plain city name either.
        return None, state, country

    return first_part, None, country


def _guessed_state_hint(city: str) -> str | None:
    """Country to read a state code with, guessed from the city name alone.

    Only India: "Chennai, TN" is Tamil Nadu, not Tennessee. For any other
    country the code outweighs the guess ("London, ON", "Paris, TX").
    """
    return COUNTRY_INDIA if infer_country_from_city(city) == COUNTRY_INDIA else None


def _split_city_state(text: str) -> tuple[str, str] | None:
    """Return a plain alphabetic ``city state`` pair, if present."""
    parts = text.strip().rsplit(maxsplit=1)
    if len(parts) != 2:
        return None
    city, state = parts
    if len(state) != 2 or not state.isalpha() or not city.replace(" ", "").isalpha():
        return None
    return city, state


def _parse_two_parts(first: str, second: str, country: str | None) -> tuple[str | None, str | None, str | None]:
    """Parse a two-part location into city/state/country."""
    second_country = country_from_part(second, first)
    city_country = infer_country_from_city(first)
    state_hint = second_country or country or _guessed_state_hint(first)
    # A known city is a city even when a state shares its name (Berlin,
    # Mexico City, Washington).
    first_state = None if city_country else extract_state(first, state_hint)
    # A part that is the country itself ("Mexico", "DE") is not a state.
    second_is_country = second_country is not None and _names_country(second, second_country)
    second_state = None if second_is_country else extract_state(second, state_hint)
    first_state_country = infer_country_from_state(first_state) if first_state else None
    second_state_country = infer_country_from_state(second_state) if second_state else None
    if (
        first_state
        and second_state
        and first_state != second_state
        and first_state_country == second_state_country
    ):
        # Two states of one country ("California, Texas"): no single city.
        return None, None, first_state_country or country

    if is_street_address(first):
        city = extract_city_from_street_address(first)
        if not city:
            city = extract_city_before_state(second)
        return city, second_state, country

    city = first if not is_fake_city(first) else None
    if second_state:
        return city, second_state, country or infer_country_from_state(second_state) or city_country

    if second_country and len(second.strip()) <= 20:
        if first_state and infer_country_from_state(first_state) == second_country:
            return None, first_state, second_country
        return city, None, second_country

    return city, None, country


def _names_country(part: str, country: str) -> bool:
    """Whether ``part`` is just a name or code for ``country``."""
    cleaned = re.sub(r"\s*\([^)]*\)", "", part).strip()
    return canonical_country(cleaned) == country or canonical_country(cleaned, allow_iso2=False) == country


def _parse_three_or_more(parts: list[str], country: str | None) -> tuple[str | None, str | None, str | None]:
    """Parse a three-or-more-part location into city/state/country."""
    street = is_street_address(parts[0])
    detected_country = country_from_part(parts[-1], parts[1] if street else parts[0])
    state_hint = detected_country or country

    if street:
        city = parts[1] if not is_fake_city(parts[1]) else None
        state = extract_state(parts[2], state_hint) if len(parts) > 2 else None
        return city, state, detected_country or country

    city = parts[0] if not is_fake_city(parts[0]) else None
    potential_state = extract_state(parts[1], state_hint)
    if potential_state and city and potential_state.lower() == city.lower() and city.lower() != "new york":
        state = None
    else:
        state = potential_state

    if not state and len(parts) > 2:
        potential_country = country_from_part(parts[2], city)
        if potential_country:
            country = potential_country

    return city, state, detected_country or country


def _infer_and_validate_country(
    city: str | None,
    state: str | None,
    country: str | None,
) -> tuple[str | None, str | None]:
    """Infer country from state/city and clear city when it is actually a country/state."""
    if not country:
        country = infer_country_from_state(state)

    inferred_from_city = None
    if not country and city:
        inferred_from_city = infer_country_from_city(city)

    if city and _is_country_or_state_city(city) and not (state and _is_state_named_city(city, state, country)):
        country = inferred_from_city or country
        city = None

    if city and city.lower() in CITY_STATE_NAMES and not state:
        country = infer_country_from_city(city) or canonical_country(city)
    if not country and city:
        country = infer_country_from_city(city)

    return country, city


def _is_state_named_city(city: str, state: str, country: str | None) -> bool:
    """A real city named after another state or a country, given its own state.

    "Washington, DC", "Victoria, BC" and "Lebanon, NH" name a city: the
    explicit state is a different place from the one the city is named after.
    "Italy, Lombardy" is not one: it repeats the location's own country.
    """
    city_clean = city.strip()
    if city_clean.lower() == state.lower() or not is_country_or_state_name(city_clean):
        return False
    if any(pattern.search(city_clean) for pattern in INVALID_CITY_PATTERNS):
        return False
    named_country = canonical_country(city_clean, allow_iso2=False)
    return named_country is None or named_country not in (country, infer_country_from_state(state))


def _is_country_or_state_city(city: str) -> bool:
    return is_country_or_state_name(city)


def normalize_location(location: str | None) -> dict[str, Any]:
    """
    Normalize location string into city, state, country.

    This is the main entry point - replaces the old geostring-based parser.
    """
    empty_result = _build_empty_result(location)

    if not location or not location.strip():
        return empty_result

    location_clean = location.strip()
    location_lower = location_clean.lower()

    remote_flags = _detect_remote(location_clean, location_lower)
    if remote_flags is not None:
        return {**empty_result, **remote_flags}

    # Only the first place of a multi-location string is stored, so its
    # country must come from that place too ("NY; San Francisco, CA" is not
    # Canada).
    has_remote_segment = _has_remote_segment(location_clean)
    location_clean = first_location(location_clean)
    country = extract_country_from_text(_ARRANGEMENT_DECORATION.sub("", location_clean))
    parts, is_remote_job = _split_and_clean_parts(location_clean)

    if not parts:
        if is_remote_job:
            return {**empty_result, "country": country, "is_remote": True}
        return empty_result

    city: str | None = None
    state: str | None = None

    if len(parts) == 1:
        city, state, country = _parse_one_part(parts[0], country)
    elif len(parts) == 2:
        city, state, country = _parse_two_parts(parts[0], parts[1], country)
    else:
        city, state, country = _parse_three_or_more(parts, country)

    if state:
        state = normalize_state_name(state)

    if city:
        raw_city = city
        city = clean_city_name(city)
        if city is None and state and _is_state_named_city(raw_city, state, country):
            city = raw_city.strip()
        if city and city.lower() not in location_lower:
            city = None

    country, city = _infer_and_validate_country(city, state, country)
    if has_remote_segment and not (city or state or country):
        # "US Remote; Anywhere": the other segment was no place after all.
        country = _remote_segment_country(location)

    full_parts = [p for p in [city, state, country] if p]
    full_location = ", ".join(full_parts) if full_parts else location_clean

    return {
        "full": full_location,
        "city": city,
        "state": state,
        "country": country,
        "all_cities": city,
        "is_remote": is_remote_job or has_remote_segment,
        "is_multi_location": has_remote_segment,
    }
