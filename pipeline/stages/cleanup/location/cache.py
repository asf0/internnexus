"""Bounded in-memory cache for location parsing results."""

from __future__ import annotations

from pipeline.infra.lru import LRUDict

DEFAULT_LOCATION_CACHE_MAX_SIZE = 10_000

_location_cache: LRUDict[str, dict[str, str | None]] | None = None


def get_location_cache() -> LRUDict[str, dict[str, str | None]]:
    global _location_cache
    if _location_cache is None:
        _location_cache = LRUDict(max_size=DEFAULT_LOCATION_CACHE_MAX_SIZE)
    return _location_cache


def close_location_cache() -> None:
    global _location_cache
    if _location_cache is not None:
        _location_cache.clear()
        _location_cache = None
