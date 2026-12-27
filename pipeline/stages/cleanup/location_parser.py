"""Location parsing logic for cleanup module."""

from __future__ import annotations

import re

from pipeline.stages.cleanup.data.loader import _OVERRIDES as LOCATION_OVERRIDES
from pipeline.stages.cleanup.data.loader import _PATTERNS as PLAIN_REMOTE_PATTERNS
from pipeline.stages.cleanup.location.cache import get_location_cache
from pipeline.stages.cleanup.location.normalize import first_location, normalize_location

_COMPILED_PLAIN_REMOTE_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern, re.IGNORECASE) for pattern in PLAIN_REMOTE_PATTERNS
)


def _is_plain_remote(location: str) -> bool:
    loc_lower = location.lower().strip()
    return any(pattern.match(loc_lower) for pattern in _COMPILED_PLAIN_REMOTE_PATTERNS)


def _parse_location_only(location: str) -> dict[str, str | None]:
    cache = get_location_cache()

    cached = cache.get(location)
    if cached is not None:
        return dict(cached)

    if _is_plain_remote(location):
        parsed: dict[str, str | None] = {"city": None, "state": None, "country": None}
        cache[location] = parsed
        return dict(parsed)

    location_key = first_location(location).lower()
    override = LOCATION_OVERRIDES.get(location_key)
    if override is not None:
        parsed = {
            "city": override["city"],
            "state": override["state"],
            "country": override["country"],
        }
        cache[location] = parsed
        return dict(parsed)

    result = normalize_location(location)
    parsed = {
        "city": result.get("city"),
        "state": result.get("state"),
        "country": result.get("country"),
    }
    cache[location] = parsed
    return dict(parsed)
