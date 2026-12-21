"""Cache module with optional Redis or in-memory TTL fallback."""

from app.infra.cache.cache_service import (
    CacheService,
    InMemoryCacheService,
    RedisService,
    close_cache_service,
    get_cache_service,
    get_redis,
)
from app.infra.cache.single_flight import get_or_compute

__all__ = [
    "CacheService",
    "InMemoryCacheService",
    "RedisService",
    "close_cache_service",
    "get_cache_service",
    "get_or_compute",
    "get_redis",
]
