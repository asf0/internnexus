"""Unit tests for pipeline/stages/cleanup/location/cache.py."""

from pipeline.infra.lru import LRUDict
from pipeline.stages.cleanup.location.cache import (
    DEFAULT_LOCATION_CACHE_MAX_SIZE,
    close_location_cache,
    get_location_cache,
)


class TestGlobalCacheFunctions:
    def setup_method(self):
        import pipeline.stages.cleanup.location.cache as cache_module

        cache_module._location_cache = None

    def test_get_location_cache_creates_bounded_lru_singleton(self):
        cache1 = get_location_cache()
        cache2 = get_location_cache()

        assert cache1 is cache2
        assert isinstance(cache1, LRUDict)
        assert cache1.max_size == DEFAULT_LOCATION_CACHE_MAX_SIZE

    def test_close_location_cache_resets_and_clears_singleton(self):
        import pipeline.stages.cleanup.location.cache as cache_module

        cache = get_location_cache()
        cache["London"] = {"city": "London", "state": None, "country": "United Kingdom"}

        close_location_cache()

        assert cache.get("London") is None
        assert cache_module._location_cache is None

    def test_close_location_cache_when_none(self):
        import pipeline.stages.cleanup.location.cache as cache_module

        cache_module._location_cache = None
        close_location_cache()
