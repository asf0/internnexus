"""Normalization of the structured location fields some ATSs send.

SmartRecruiters, Ashby, Recruitee and Workable return city, region and
country as separate fields. Those are exact where the free-text location has
to be guessed, so ingest keeps them (normalized to the same vocabulary the
location parser produces) and cleanup only parses jobs that have none.
"""

from __future__ import annotations

import re

from pipeline.stages.cleanup.location.city_parser import is_country_or_state_name, is_fake_city
from pipeline.stages.cleanup.location.constants import (
    CITIES_AS_STATES,
    CITY_STATE_NAMES,
    COUNTRIES_AS_STATES,
    INVALID_CITY_PATTERNS,
    INVALID_STATES,
    STATE_CODE_PATTERN,
)
from pipeline.stages.cleanup.location.country_parser import canonical_country
from pipeline.stages.cleanup.location.state_parser import expand_state_abbreviation, normalize_state_name


#: Sources whose adapters send a structured location (see ``with_source_location``
#: in ``stages/ingest/board_processing.py``). Cleanup never re-parses a job from
#: these that already has location fields, even with ``--all``: they came from
#: the ATS and are more accurate than a parse of the free text.
SOURCES_WITH_STRUCTURED_LOCATION = frozenset({"smartrecruiters", "ashby", "recruitee", "workable"})


def normalize_source_location(
    city: str | None, state: str | None, country: str | None
) -> tuple[str | None, str | None, str] | None:
    """Return normalized ``(city, state, country)``, or ``None`` to parse instead.

    ``None`` means the fields are not worth keeping and cleanup should parse
    the free-text location as before: no city or state was sent (Lever sends
    a country only, which would leave a job with no city and stop cleanup from
    parsing it), or the country is missing or unrecognised.
    """
    resolved_country = canonical_country(country)
    city = _clean(city)
    state = _clean(state)
    if resolved_country is None or not (city or state):
        return None

    if state is not None:
        state = _normalize_state(state, resolved_country)
    if city is not None and _drop_city(city, state, resolved_country):
        city = None
    if state is not None and city is not None and state.lower() == city.lower() and city.lower() != "new york":
        # "Utrecht, Utrecht" or "Singapore, Singapore": the region repeats
        # the city and adds nothing.
        state = None
    if city is None and state is None:
        # Nothing but the country survived ("Remote", "Luxembourg"): parse the
        # free text instead, so stored ATS fields always include a city or
        # state (cleanup's skip in ``loop.py`` relies on that).
        return None
    return city, state, resolved_country


_WORD = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)?")


def _clean(value: str | None) -> str | None:
    """Collapse whitespace and fix single-case names ("bangalore" -> "Bangalore").

    SmartRecruiters sends many cities in lower case. Mixed-case values are
    kept as sent, and short all-caps values (state codes such as "CA" or
    "NSW") are left for state expansion.
    """
    if value is None:
        return None
    value = " ".join(value.split())
    if not value:
        return None
    if value.islower() or (value.isupper() and len(value) > 3):
        value = _WORD.sub(lambda match: match.group(0).capitalize(), value)
    return value


def _drop_city(city: str, state: str | None, country: str) -> bool:
    """Mirror of the city rules in ``stages/cleanup/normalizer.py``.

    Values the SQL normalizer would clear are cleared here, so it never
    rewrites a location ingest stored (which the next content change would
    then write back). ``state`` is the normalized one.
    """
    return (
        is_fake_city(city)
        or (canonical_country(city, allow_iso2=False) == country and city.lower() not in CITY_STATE_NAMES)
        # "Ontario" alone is the province; "Ontario, California" is a city.
        or (
            is_country_or_state_name(city)
            and (state is None or state.lower() == city.lower() or re.match(STATE_CODE_PATTERN, state) is not None)
        )
        or any(pattern.search(city) for pattern in INVALID_CITY_PATTERNS)
    )


_STATE_CODE_SUFFIX = re.compile(r"\s+\([A-Z]{2,3}\)$", re.IGNORECASE)


def _normalize_state(state: str, country: str) -> str | None:
    """Normalize a region; mirrors the state rules in ``normalizer.py``."""
    if state in COUNTRIES_AS_STATES or state in INVALID_STATES or state in CITIES_AS_STATES:
        return None
    if canonical_country(state, allow_iso2=False) == country:
        # The region repeats the country ("Singapore", "Hong Kong").
        return None
    if len(state) == 2 and state.isalpha():
        expanded = expand_state_abbreviation(state, country)
        if expanded is not None:
            state = expanded
    # "Texas (TX)" is Texas.
    normalized = normalize_state_name(_STATE_CODE_SUFFIX.sub("", state))
    if normalized is None or normalized in COUNTRIES_AS_STATES or normalized in INVALID_STATES:
        return None
    return None if normalized in CITIES_AS_STATES else normalized
