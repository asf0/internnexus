"""Unit tests for shared database engine/session factory builders."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncEngine

import internnexus_core.db as db_module
from internnexus_core.db import (
    DatabaseRuntime,
    create_async_engine_with_pooling,
    create_sync_engine_with_pooling,
    make_async_sessionmaker,
    make_sync_sessionmaker,
)


def test_create_async_engine_with_pooling_returns_async_engine():
    engine = create_async_engine_with_pooling(
        "postgresql+asyncpg://user:pass@localhost/db",
    )
    assert isinstance(engine, AsyncEngine)
    assert engine.url.drivername == "postgresql+asyncpg"
    assert engine.url.username == "user"
    assert engine.url.host == "localhost"
    assert engine.url.database == "db"


def test_create_async_engine_with_pooling_uses_custom_sizes():
    engine = create_async_engine_with_pooling(
        "postgresql+asyncpg://user:pass@localhost/db",
        pool_size=5,
        max_overflow=10,
    )
    assert engine.pool.size() == 5
    assert engine.pool._max_overflow == 10


def test_create_sync_engine_with_pooling_uses_psycopg2_driver():
    engine = create_sync_engine_with_pooling(
        "postgresql+asyncpg://user:pass@localhost/db",
    )
    assert isinstance(engine, Engine)
    assert engine.url.drivername == "postgresql+psycopg2"
    assert engine.url.username == "user"
    assert engine.url.host == "localhost"
    assert engine.url.database == "db"


def test_create_sync_engine_with_pooling_uses_custom_sizes():
    engine = create_sync_engine_with_pooling(
        "postgresql+asyncpg://user:pass@localhost/db",
        pool_size=3,
        max_overflow=7,
    )
    assert engine.pool.size() == 3
    assert engine.pool._max_overflow == 7


@pytest.mark.asyncio
async def test_make_async_sessionmaker_is_bound_to_engine():
    engine = create_async_engine_with_pooling(
        "postgresql+asyncpg://user:pass@localhost/db",
    )
    session_maker = make_async_sessionmaker(engine)
    assert session_maker.kw["bind"] is engine


def test_make_sync_sessionmaker_is_bound_to_engine():
    engine = create_sync_engine_with_pooling(
        "postgresql+asyncpg://user:pass@localhost/db",
    )
    session_maker = make_sync_sessionmaker(engine)
    assert session_maker.kw["bind"] is engine


def test_create_async_engine_with_pooling_omits_connect_args_by_default(monkeypatch):
    captured_kwargs: dict = {}

    def fake_create_async_engine(url, **kwargs):
        captured_kwargs.update(kwargs)
        return MagicMock(spec=AsyncEngine)

    monkeypatch.setattr(db_module, "create_async_engine", fake_create_async_engine)

    create_async_engine_with_pooling("postgresql+asyncpg://user:pass@localhost/db")

    assert "connect_args" not in captured_kwargs


def test_create_async_engine_with_pooling_passes_statement_cache_size(monkeypatch):
    captured_kwargs: dict = {}

    def fake_create_async_engine(url, **kwargs):
        captured_kwargs.update(kwargs)
        return MagicMock(spec=AsyncEngine)

    monkeypatch.setattr(db_module, "create_async_engine", fake_create_async_engine)

    create_async_engine_with_pooling(
        "postgresql+asyncpg://user:pass@localhost/db",
        statement_cache_size=0,
    )

    assert captured_kwargs["connect_args"] == {"statement_cache_size": 0}


def test_database_runtime_threads_statement_cache_size_to_async_engine_only(monkeypatch):
    async_calls: list[dict] = []
    sync_calls: list[dict] = []

    def fake_create_async_engine(url, **kwargs):
        async_calls.append(kwargs)
        return MagicMock(spec=AsyncEngine)

    def fake_create_engine(url, **kwargs):
        sync_calls.append(kwargs)
        return MagicMock(spec=Engine)

    monkeypatch.setattr(db_module, "create_async_engine", fake_create_async_engine)
    monkeypatch.setattr(db_module, "create_engine", fake_create_engine)

    runtime = DatabaseRuntime(
        "postgresql+asyncpg://user:pass@localhost/db",
        pool_size=5,
        max_overflow=5,
        statement_cache_size=0,
    )

    assert len(async_calls) == 1
    assert async_calls[0]["connect_args"] == {"statement_cache_size": 0}

    runtime.get_sync_engine()

    assert len(sync_calls) == 1
    assert "connect_args" not in sync_calls[0]
    assert "statement_cache_size" not in sync_calls[0]


@pytest.mark.asyncio
async def test_recreate_session_safely_reapplies_statement_cache_size(monkeypatch):
    async_calls: list[dict] = []

    def fake_create_async_engine(url, **kwargs):
        engine = MagicMock(spec=AsyncEngine)

        async def fake_dispose():
            return None

        engine.dispose = fake_dispose
        async_calls.append(kwargs)
        return engine

    monkeypatch.setattr(db_module, "create_async_engine", fake_create_async_engine)

    runtime = DatabaseRuntime(
        "postgresql+asyncpg://user:pass@localhost/db",
        pool_size=5,
        max_overflow=5,
        statement_cache_size=0,
    )
    assert len(async_calls) == 1
    assert async_calls[0]["connect_args"] == {"statement_cache_size": 0}

    # Patch the session factory so recreate_session_safely's health check
    # doesn't need a real database connection.
    session = MagicMock()

    async def fake_execute(*args, **kwargs):
        return None

    session.execute = fake_execute

    class FakeSessionCM:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *args):
            return None

    monkeypatch.setattr(db_module, "make_async_sessionmaker", lambda engine: (lambda: FakeSessionCM()))

    result = await runtime.recreate_session_safely()

    assert result is True
    assert len(async_calls) == 2
    assert async_calls[1]["connect_args"] == {"statement_cache_size": 0}


def _make_fake_async_engine(events: list[str], label: str) -> MagicMock:
    engine = MagicMock(spec=AsyncEngine)
    engine.disposed = False

    async def fake_dispose() -> None:
        engine.disposed = True
        events.append(f"dispose:{label}")

    engine.dispose = fake_dispose
    return engine


def _make_fake_sync_engine(events: list[str], label: str) -> MagicMock:
    engine = MagicMock(spec=Engine)
    engine.disposed = False

    def fake_dispose() -> None:
        engine.disposed = True
        events.append(f"dispose:{label}")

    engine.dispose = fake_dispose
    return engine


@pytest.mark.asyncio
async def test_recreate_session_safely_keeps_existing_engines_when_health_check_fails(monkeypatch):
    events: list[str] = []
    async_engines: list[MagicMock] = []
    sync_engines: list[MagicMock] = []

    def fake_create_async_engine(url, **kwargs):
        engine = _make_fake_async_engine(events, f"async-{len(async_engines)}")
        async_engines.append(engine)
        return engine

    def fake_create_engine(url, **kwargs):
        engine = _make_fake_sync_engine(events, f"sync-{len(sync_engines)}")
        sync_engines.append(engine)
        return engine

    monkeypatch.setattr(db_module, "create_async_engine", fake_create_async_engine)
    monkeypatch.setattr(db_module, "create_engine", fake_create_engine)

    runtime = DatabaseRuntime("postgresql+asyncpg://user:pass@localhost/db", pool_size=5, max_overflow=5)
    runtime.get_sync_engine()

    orig_async = runtime.async_engine
    orig_async_session = runtime.async_session_local
    orig_sync = runtime.sync_engine
    orig_sync_session = runtime.session_local

    class FailingSessionCM:
        async def __aenter__(self):
            session = MagicMock()

            async def failing_execute(*args, **kwargs):
                events.append("probe:fail")
                raise RuntimeError("db down")

            session.execute = failing_execute
            return session

        async def __aexit__(self, *args):
            return None

    monkeypatch.setattr(db_module, "make_async_sessionmaker", lambda engine: (lambda: FailingSessionCM()))

    result = await runtime.recreate_session_safely()

    assert result is False
    assert runtime.async_engine is orig_async
    assert runtime.async_session_local is orig_async_session
    assert runtime.sync_engine is orig_sync
    assert runtime.session_local is orig_sync_session
    assert async_engines[0].disposed is False
    assert sync_engines[0].disposed is False
    assert async_engines[1].disposed is True
    assert sync_engines[1].disposed is True
    assert events == ["probe:fail", "dispose:async-1", "dispose:sync-1"]


@pytest.mark.asyncio
async def test_recreate_session_safely_keeps_existing_engines_when_sync_creation_fails(monkeypatch):
    events: list[str] = []
    async_engines: list[MagicMock] = []
    sync_engines: list[MagicMock] = []

    def fake_create_async_engine(url, **kwargs):
        engine = _make_fake_async_engine(events, f"async-{len(async_engines)}")
        async_engines.append(engine)
        return engine

    def fake_create_engine(url, **kwargs):
        if len(sync_engines) >= 1:
            raise RuntimeError("sync pool init failed")
        engine = _make_fake_sync_engine(events, f"sync-{len(sync_engines)}")
        sync_engines.append(engine)
        return engine

    monkeypatch.setattr(db_module, "create_async_engine", fake_create_async_engine)
    monkeypatch.setattr(db_module, "create_engine", fake_create_engine)

    runtime = DatabaseRuntime("postgresql+asyncpg://user:pass@localhost/db", pool_size=5, max_overflow=5)
    runtime.get_sync_engine()

    orig_async = runtime.async_engine
    orig_async_session = runtime.async_session_local
    orig_sync = runtime.sync_engine
    orig_sync_session = runtime.session_local

    result = await runtime.recreate_session_safely()

    assert result is False
    assert runtime.async_engine is orig_async
    assert runtime.async_session_local is orig_async_session
    assert runtime.sync_engine is orig_sync
    assert runtime.session_local is orig_sync_session
    assert async_engines[0].disposed is False
    assert sync_engines[0].disposed is False
    assert async_engines[1].disposed is True
    assert events == ["dispose:async-1"]


@pytest.mark.asyncio
async def test_recreate_session_safely_disposes_old_engines_only_after_health_check(monkeypatch):
    events: list[str] = []
    async_engines: list[MagicMock] = []
    sync_engines: list[MagicMock] = []

    def fake_create_async_engine(url, **kwargs):
        engine = _make_fake_async_engine(events, f"async-{len(async_engines)}")
        async_engines.append(engine)
        return engine

    def fake_create_engine(url, **kwargs):
        engine = _make_fake_sync_engine(events, f"sync-{len(sync_engines)}")
        sync_engines.append(engine)
        return engine

    monkeypatch.setattr(db_module, "create_async_engine", fake_create_async_engine)
    monkeypatch.setattr(db_module, "create_engine", fake_create_engine)

    runtime = DatabaseRuntime("postgresql+asyncpg://user:pass@localhost/db", pool_size=5, max_overflow=5)
    runtime.get_sync_engine()

    class PassingSessionCM:
        async def __aenter__(self):
            session = MagicMock()

            async def passing_execute(*args, **kwargs):
                events.append("probe:ok")
                return None

            session.execute = passing_execute
            return session

        async def __aexit__(self, *args):
            return None

    monkeypatch.setattr(db_module, "make_async_sessionmaker", lambda engine: (lambda: PassingSessionCM()))

    result = await runtime.recreate_session_safely()

    assert result is True
    assert runtime.async_engine is async_engines[1]
    assert runtime.sync_engine is sync_engines[1]
    assert async_engines[0].disposed is True
    assert sync_engines[0].disposed is True
    assert async_engines[1].disposed is False
    assert sync_engines[1].disposed is False
    assert events == ["probe:ok", "dispose:async-0", "dispose:sync-0"]
