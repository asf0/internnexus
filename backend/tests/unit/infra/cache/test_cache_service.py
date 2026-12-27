"""Tests for the cache service: in-memory fallback and cache factory."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from app.infra.cache.cache_service import (
    CacheService,
    InMemoryCacheService,
    close_cache_service,
    get_cache_service,
)


class TestInMemoryCacheService:
    """Tests for InMemoryCacheService protocol compliance."""

    @pytest.fixture
    def cache(self) -> InMemoryCacheService:
        return InMemoryCacheService(maxsize=10)

    @pytest.mark.asyncio
    async def test_get_returns_none_for_missing_key(self, cache: InMemoryCacheService) -> None:
        result = await cache.get("nonexistent")
        assert result is None

    @pytest.mark.asyncio
    async def test_set_and_get_roundtrip(self, cache: InMemoryCacheService) -> None:
        await cache.set("key1", {"value": 42}, ttl=60)
        result = await cache.get("key1")
        assert result == {"value": 42}

    @pytest.mark.asyncio
    async def test_expired_entry_returns_none(self, cache: InMemoryCacheService) -> None:
        await cache.set("key1", "data", ttl=0)
        await asyncio.sleep(0.01)
        result = await cache.get("key1")
        assert result is None

    @pytest.mark.asyncio
    async def test_delete_removes_entry(self, cache: InMemoryCacheService) -> None:
        await cache.set("key1", "data", ttl=60)
        deleted = await cache.delete("key1")
        assert deleted is True
        assert await cache.get("key1") is None

    @pytest.mark.asyncio
    async def test_delete_missing_key_returns_true(self, cache: InMemoryCacheService) -> None:
        deleted = await cache.delete("nonexistent")
        assert deleted is True

    @pytest.mark.asyncio
    async def test_maxsize_eviction(self, cache: InMemoryCacheService) -> None:
        for i in range(15):
            await cache.set(f"key{i}", i, ttl=60)
        assert len(cache._cache) <= 10

    @pytest.mark.asyncio
    async def test_close_clears_cache(self, cache: InMemoryCacheService) -> None:
        await cache.set("key1", "data", ttl=60)
        await cache.close()
        assert await cache.get("key1") is None

    @pytest.mark.asyncio
    async def test_set_serializes_pydantic_models(self, cache: InMemoryCacheService) -> None:
        class FakeModel:
            def model_dump(self, mode: str = "python") -> dict:
                return {"id": 1, "name": "test"}

        await cache.set("model_key", FakeModel(), ttl=60)
        result = await cache.get("model_key")
        assert result == {"id": 1, "name": "test"}

    @pytest.mark.asyncio
    async def test_set_serializes_pydantic_models_with_uuid_and_datetime(
        self, cache: InMemoryCacheService
    ) -> None:
        from datetime import datetime, timezone
        from decimal import Decimal
        from uuid import UUID, uuid4

        from pydantic import BaseModel

        class RichModel(BaseModel):
            id: UUID
            created_at: datetime
            score: Decimal

        item_id = uuid4()
        ts = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
        model = RichModel(id=item_id, created_at=ts, score=Decimal("0.95"))

        assert await cache.set("rich_model", model, ttl=60) is True
        result = await cache.get("rich_model")
        assert result["id"] == str(item_id)
        assert result["score"] == "0.95"
        assert result["created_at"].startswith("2026-12-01T12:00:00")

    @pytest.mark.asyncio
    async def test_redis_service_imports_redis_and_handles_serialization_errors(self) -> None:
        from unittest.mock import AsyncMock

        from app.infra.cache.cache_service import RedisService, _import_redis

        redis_mod = _import_redis()
        assert hasattr(redis_mod, "Redis")

        client = AsyncMock()
        service = RedisService(client=client)

        class BrokenModel:
            def model_dump(self, mode: str = "python") -> dict:
                raise ValueError("cannot dump")

        assert await service.set("bad", BrokenModel(), ttl=60) is False
        client.setex.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_protocol_compliance(self, cache: InMemoryCacheService) -> None:
        assert isinstance(cache, CacheService)


class TestCacheFactory:
    """Tests for get_cache_service factory behavior."""

    @pytest.fixture(autouse=True)
    async def _reset_process_cache(self) -> None:
        await close_cache_service()
        yield
        await close_cache_service()

    @pytest.mark.asyncio
    async def test_returns_in_memory_when_redis_url_empty(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            "app.infra.cache.cache_service.get_settings",
            lambda: SimpleNamespace(redis_url=""),
        )
        service = get_cache_service()
        assert isinstance(service, InMemoryCacheService)

    @pytest.mark.asyncio
    async def test_in_memory_service_is_shared_across_factory_calls(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "app.infra.cache.cache_service.get_settings",
            lambda: SimpleNamespace(redis_url=""),
        )

        first = get_cache_service()
        second = get_cache_service()

        assert first is second
        await first.set("shared:key", {"value": 42}, ttl=60)
        assert await second.get("shared:key") == {"value": 42}


class TestInMemoryCacheBounds:
    """Entry counts alone did not bound memory, and eviction ignored use."""

    @pytest.mark.asyncio
    async def test_total_bytes_are_bounded(self) -> None:
        cache = InMemoryCacheService(maxsize=1000, max_bytes=10_000)
        for index in range(50):
            await cache.set(f"key{index}", "x" * 1_000, ttl=60)

        assert cache._bytes <= 10_000
        assert cache._bytes == sum(len(value) for value, _ in cache._cache.values())
        assert await cache.get("key49") == "x" * 1_000
        assert await cache.get("key0") is None

    @pytest.mark.asyncio
    async def test_value_larger_than_budget_is_refused_without_evicting_others(self) -> None:
        cache = InMemoryCacheService(maxsize=1000, max_bytes=1_000)
        await cache.set("small", "ok", ttl=60)

        assert await cache.set("huge", "x" * 5_000, ttl=60) is False
        assert await cache.get("huge") is None
        assert await cache.get("small") == "ok"

    @pytest.mark.asyncio
    async def test_reads_protect_an_entry_from_eviction(self) -> None:
        cache = InMemoryCacheService(maxsize=3)
        await cache.set("session", "keep", ttl=60)
        await cache.set("b", 1, ttl=60)
        await cache.set("c", 2, ttl=60)

        assert await cache.get("session") == "keep"  # now the most recently used
        await cache.set("d", 3, ttl=60)
        await cache.set("e", 4, ttl=60)

        assert await cache.get("session") == "keep"
        assert await cache.get("b") is None

    @pytest.mark.asyncio
    async def test_overwrite_and_delete_keep_byte_accounting_exact(self) -> None:
        cache = InMemoryCacheService(maxsize=10, max_bytes=10_000)
        await cache.set("a", "x" * 100, ttl=60)
        await cache.set("a", "y" * 10, ttl=60)
        await cache.set("b", "z" * 50, ttl=60)
        await cache.delete("b")
        await cache.delete_pattern("nothing*")

        assert cache._bytes == len(json.dumps("y" * 10))

    @pytest.mark.asyncio
    async def test_match_sessions_use_their_own_store(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from app.infra.cache import cache_service as module

        monkeypatch.setattr(module, "get_settings", lambda: SimpleNamespace(redis_url=""))
        await close_cache_service()
        try:
            general = module.get_cache_service()
            match_store = module.get_match_cache_store()

            assert match_store is not general
            assert module.get_match_cache_store() is match_store
            await match_store.set("match:u:s", [1], ttl=60)
            for index in range(1500):
                await general.set(f"job:{index}", index, ttl=60)
            # Job-page traffic can no longer push a live match session out.
            assert await match_store.get("match:u:s") == [1]
        finally:
            await close_cache_service()

    @pytest.mark.asyncio
    async def test_searches_use_their_own_store(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from app.infra.cache import cache_service as module

        monkeypatch.setattr(module, "get_settings", lambda: SimpleNamespace(redis_url=""))
        await close_cache_service()
        try:
            searches = module.get_search_cache_store()
            assert module.get_search_cache_store() is searches
            await searches.set("jobs:search", [1], ttl=10_800)
            for index in range(1500):  # a crawler reading job pages
                await module.get_cache_service().set(f"job:{index}", index, ttl=300)
            assert await searches.get("jobs:search") == [1]
        finally:
            await close_cache_service()
        assert module.get_search_cache_store() is not searches
        await close_cache_service()

    @pytest.mark.asyncio
    async def test_redis_delete_pattern_batches_deletes(self) -> None:
        from app.infra.cache.cache_service import RedisService

        delete_calls: list[tuple[str, ...]] = []

        class _FakeRedisClient:
            async def scan_iter(self, match: str):
                for idx in range(450):
                    yield f"match:{idx}"

            async def delete(self, *keys: str) -> int:
                delete_calls.append(keys)
                return len(keys)

        service = RedisService("redis://unused")
        service._client = _FakeRedisClient()  # type: ignore[assignment]

        deleted = await service.delete_pattern("match:*")

        assert deleted == 450
        assert [len(batch) for batch in delete_calls] == [200, 200, 50]
