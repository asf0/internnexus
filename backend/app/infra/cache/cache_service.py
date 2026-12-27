"""Cache service with optional Redis or in-memory TTL fallback.

Redis is a soft optional dependency: the ``redis`` package is only imported
when ``REDIS_URL`` is configured. If it is missing from the environment, an
in-memory TTL cache is used instead.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Protocol, runtime_checkable

from app.infra.config import get_settings

logger = logging.getLogger(__name__)

_pool: Any | None = None
_in_memory_service: InMemoryCacheService | None = None

# In-memory cache defaults when Redis is not configured. Entry counts alone do
# not bound memory (one match session is several MB), so each store also has a
# byte budget sized for the backend container's 512 MB limit.
_DEFAULT_IN_MEMORY_MAXSIZE = 1000
_DEFAULT_IN_MEMORY_MAX_BYTES = 48 * 1024 * 1024
_MATCH_IN_MEMORY_MAXSIZE = 200
_MATCH_IN_MEMORY_MAX_BYTES = 96 * 1024 * 1024
_in_memory_match_service: InMemoryCacheService | None = None
# A search is a page (8 KB), a count and a location facet (up to 65 KB): about 650
# of them fit.
_SEARCH_IN_MEMORY_MAXSIZE = 5000
_SEARCH_IN_MEMORY_MAX_BYTES = 48 * 1024 * 1024
_in_memory_search_service: InMemoryCacheService | None = None


def _import_redis() -> Any:
    """Lazily import redis.asyncio only when REDIS_URL is configured."""
    try:
        import redis.asyncio as redis
    except ImportError as exc:
        raise RuntimeError(
            "Redis is configured but the 'redis' package is not installed. "
            "Install it or leave REDIS_URL empty to use the in-memory cache."
        ) from exc
    return redis


def get_redis_pool() -> Any:
    """Get or create the Redis connection pool."""
    global _pool
    if _pool is None:
        redis = _import_redis()
        settings = get_settings()
        if not settings.redis_url:
            raise RuntimeError("Redis is not configured (REDIS_URL is empty)")
        _pool = redis.ConnectionPool.from_url(
            settings.redis_url,
            decode_responses=True,
            max_connections=20,
        )
        logger.info("Redis connection pool created")
    return _pool


def get_redis() -> Any:
    """Get a Redis client from the connection pool."""
    redis = _import_redis()
    pool = get_redis_pool()
    return redis.Redis(connection_pool=pool)


async def close_redis_pool() -> None:
    """Close the Redis connection pool. Call on app shutdown."""
    global _pool
    if _pool is not None:
        await _pool.disconnect()
        _pool = None
        logger.info("Redis connection pool closed")


async def close_cache_service() -> None:
    """Close process-level cache resources used by the application."""
    global _in_memory_service, _in_memory_match_service, _in_memory_search_service
    await close_redis_pool()
    if _in_memory_service is not None:
        await _in_memory_service.close()
        _in_memory_service = None
        logger.info("In-memory cache cleared")
    if _in_memory_match_service is not None:
        await _in_memory_match_service.close()
        _in_memory_match_service = None
    if _in_memory_search_service is not None:
        await _in_memory_search_service.close()
        _in_memory_search_service = None


def _serialize(value: Any) -> str:
    """Serialize a value to JSON, handling Pydantic and SQLAlchemy ORM models."""
    if hasattr(value, "model_dump"):
        return json.dumps(value.model_dump(mode="json"), default=str)
    if hasattr(value, "__dict__") and hasattr(value.__class__, "__tablename__"):
        # SQLAlchemy ORM model - convert to dict
        from sqlalchemy.inspection import inspect as sa_inspect

        mapper = sa_inspect(value.__class__)
        data = {c.key: getattr(value, c.key) for c in mapper.columns}
        return json.dumps(data, default=str)
    return json.dumps(value, default=str)


@runtime_checkable
class CacheService(Protocol):
    """Protocol implemented by both Redis and in-memory cache services.

    Note: InMemoryCacheService is safe only for single-worker deployments.
    When running more than 1 uvicorn worker, configure REDIS_URL.
    """

    async def get(self, key: str) -> Any | None: ...
    async def set(self, key: str, value: Any, ttl: int = 3600) -> bool: ...
    async def delete(self, key: str) -> bool: ...
    async def delete_pattern(self, pattern: str) -> int: ...
    async def close(self) -> None: ...


class RedisService:
    """Redis cache service with common operations."""

    def __init__(self, client: Any | None = None):
        self._client = client
        self._owns_client = client is None

    def _get_client(self) -> Any:
        if self._client is None:
            self._client = get_redis()
        return self._client

    async def close(self) -> None:
        """Close the client if we own it."""
        if self._owns_client and self._client is not None:
            await self._client.close()
            self._client = None

    async def get(self, key: str) -> Any | None:
        """Get a value from cache."""
        client = self._get_client()
        redis = _import_redis()
        try:
            value = await client.get(key)
            if value:
                logger.debug(f"[CACHE] hit: {key[:50]}...")
                return json.loads(value)
            logger.debug(f"[CACHE] miss: {key[:50]}...")
            return None
        except (redis.RedisError, json.JSONDecodeError) as e:
            logger.warning(f"Cache get error for key {key}: {e}")
            return None

    async def set(self, key: str, value: Any, ttl: int = 3600) -> bool:
        """Set a value in cache with TTL."""
        client = self._get_client()
        redis = _import_redis()
        try:
            serialized = _serialize(value)
            await client.setex(key, ttl, serialized)
            return True
        except (redis.RedisError, TypeError, ValueError) as e:
            logger.warning(f"Cache set error for key {key}: {e}")
            return False

    async def delete(self, key: str) -> bool:
        """Delete a key from cache."""
        client = self._get_client()
        redis = _import_redis()
        try:
            await client.delete(key)
            return True
        except redis.RedisError as e:
            logger.warning(f"Cache delete error for key {key}: {e}")
            return False

    async def delete_pattern(self, pattern: str) -> int:
        """Delete all keys matching a glob-style pattern."""
        client = self._get_client()
        redis = _import_redis()
        count = 0
        batch: list[Any] = []
        batch_size = 200
        try:
            async for key in client.scan_iter(match=pattern):
                batch.append(key)
                if len(batch) >= batch_size:
                    await client.delete(*batch)
                    count += len(batch)
                    batch.clear()
            if batch:
                await client.delete(*batch)
                count += len(batch)
            return count
        except redis.RedisError as e:
            logger.warning(f"Cache delete_pattern error for pattern {pattern}: {e}")
            return count


class InMemoryCacheService:
    """In-memory TTL cache service implementing the same protocol as RedisService.

    Bounded by entry count and by total serialized size, evicting the least
    recently used entry first. Reads refresh an entry's position, so a value
    someone is actively paging through is not pushed out by unrelated writes.
    """

    def __init__(
        self,
        maxsize: int = _DEFAULT_IN_MEMORY_MAXSIZE,
        max_bytes: int | None = _DEFAULT_IN_MEMORY_MAX_BYTES,
    ):
        self._cache: dict[str, tuple[str, float]] = {}
        self._maxsize = maxsize
        self._max_bytes = max_bytes
        self._bytes = 0
        self._lock = asyncio.Lock()

    def _remove(self, key: str) -> None:
        entry = self._cache.pop(key, None)
        if entry is not None:
            self._bytes -= len(entry[0])

    def _prune_expired(self) -> None:
        """Remove entries whose TTL has expired."""
        now = time.monotonic()
        expired = [key for key, (_, expiry) in self._cache.items() if expiry <= now]
        for key in expired:
            self._remove(key)

    def _enforce_size(self) -> None:
        """Evict least recently used entries until count and byte budgets hold."""
        while self._cache and (
            len(self._cache) > self._maxsize
            or (self._max_bytes is not None and self._bytes > self._max_bytes)
        ):
            self._remove(next(iter(self._cache)))

    async def close(self) -> None:
        """Clear the in-memory cache."""
        async with self._lock:
            self._cache.clear()
            self._bytes = 0

    async def get(self, key: str) -> Any | None:
        """Get a value from the in-memory cache."""
        async with self._lock:
            entry = self._cache.get(key)
            if entry is None:
                logger.debug(f"[CACHE] miss: {key[:50]}...")
                return None

            value_json, expiry = entry
            if time.monotonic() >= expiry:
                self._remove(key)
                logger.debug(f"[CACHE] miss: {key[:50]}...")
                return None

            # Mark as most recently used (dicts keep insertion order).
            self._cache[key] = self._cache.pop(key)
            logger.debug(f"[CACHE] hit: {key[:50]}...")
            try:
                return json.loads(value_json)
            except json.JSONDecodeError as e:
                logger.warning(f"Cache get decode error for key {key}: {e}")
                return None

    async def set(self, key: str, value: Any, ttl: int = 3600) -> bool:
        """Set a value in the in-memory cache with per-key TTL."""
        async with self._lock:
            try:
                serialized = _serialize(value)
            except (TypeError, ValueError) as e:
                logger.warning(f"Cache set serialization error for key {key}: {e}")
                return False

            if self._max_bytes is not None and len(serialized) > self._max_bytes:
                # Storing it would evict everything else and still not fit.
                self._remove(key)
                logger.warning(f"Cache set skipped for key {key[:50]}: value exceeds the cache byte budget")
                return False

            expiry = time.monotonic() + ttl
            self._remove(key)
            self._cache[key] = (serialized, expiry)
            self._bytes += len(serialized)
            self._prune_expired()
            self._enforce_size()
            return True

    async def delete(self, key: str) -> bool:
        """Delete a key from the in-memory cache."""
        async with self._lock:
            self._remove(key)
            return True

    async def delete_pattern(self, pattern: str) -> int:
        """Delete all keys matching a glob-style pattern."""
        import fnmatch

        async with self._lock:
            to_delete = [k for k in self._cache if fnmatch.fnmatch(k, pattern)]
            for k in to_delete:
                self._remove(k)
            return len(to_delete)


def get_cache_service() -> RedisService | InMemoryCacheService:
    """Return a cache service: Redis when configured, otherwise in-memory."""
    global _in_memory_service
    settings = get_settings()
    if settings.redis_url:
        return RedisService()
    if _in_memory_service is None:
        _in_memory_service = InMemoryCacheService()
    return _in_memory_service


def get_match_cache_store() -> RedisService | InMemoryCacheService:
    """Return the store for resume-match sessions.

    Without Redis, sessions get their own in-memory store. Sharing the general
    cache let ordinary job-page traffic evict a session a user was paging
    through, and let sessions (several MB each) crowd out everything else.
    """
    global _in_memory_match_service
    settings = get_settings()
    if settings.redis_url:
        return RedisService()
    if _in_memory_match_service is None:
        _in_memory_match_service = InMemoryCacheService(
            maxsize=_MATCH_IN_MEMORY_MAXSIZE,
            max_bytes=_MATCH_IN_MEMORY_MAX_BYTES,
        )
    return _in_memory_match_service


def get_search_cache_store() -> RedisService | InMemoryCacheService:
    """Return the store for job searches, facets and filter lists.

    These are kept for hours (see ``services/jobs/catalog_version.py``). In the
    general store, a crawler reading job pages at three entries each would push
    them out within minutes.
    """
    global _in_memory_search_service
    settings = get_settings()
    if settings.redis_url:
        return RedisService()
    if _in_memory_search_service is None:
        _in_memory_search_service = InMemoryCacheService(
            maxsize=_SEARCH_IN_MEMORY_MAXSIZE,
            max_bytes=_SEARCH_IN_MEMORY_MAX_BYTES,
        )
    return _in_memory_search_service
