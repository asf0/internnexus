from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import TYPE_CHECKING

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.infra.config import get_settings
from internnexus_core.db import DatabaseRuntime
from internnexus_core.models import Base

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine
    from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker
    from sqlalchemy.orm import Session, sessionmaker

    async_engine: AsyncEngine
    sync_engine: Engine | None
    AsyncSessionLocal: async_sessionmaker[AsyncSession]
    SessionLocal: sessionmaker[Session]

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]

__all__ = [
    "Base",
    "SessionFactory",
    "dispose_engines",
    "get_db",
    "get_session_factory",
    "get_sync_engine",
    "heavy_query_session",
    "recreate_session_safely",
]

# Slow reads (listing counts and pages, location facets) at once in this
# process. The pool holds 5+5 connections and pgbouncer 10 for the API and the
# MCP server together, so two processes at this limit still leave some free
# for sign-ins, job pages and health checks.
MAX_CONCURRENT_HEAVY_QUERIES = 3
HEAVY_QUERY_WAIT_SECONDS = 30.0
_heavy_query_slots = asyncio.Semaphore(MAX_CONCURRENT_HEAVY_QUERIES)


settings = get_settings()

_runtime = DatabaseRuntime(
    settings.resolved_database_url,
    pool_size=settings.db_pool_size,
    max_overflow=settings.db_max_overflow,
    statement_cache_size=settings.db_statement_cache_size,
)

# Engines and session factories (async_engine, AsyncSessionLocal, ...) resolve
# through the runtime so recreate/dispose rebinds stay visible at module level.
__getattr__ = _runtime.module_getattr(__name__)
get_db = _runtime.get_db
get_sync_engine = _runtime.get_sync_engine
dispose_engines = _runtime.dispose_engines
recreate_session_safely = _runtime.recreate_session_safely


def get_session_factory() -> SessionFactory:
    """The current session factory, for work that must not use the request's session."""
    return _runtime.async_session_local


@asynccontextmanager
async def heavy_query_session(session_factory: SessionFactory | None = None) -> AsyncIterator[AsyncSession]:
    """Open a session for one slow read, with a bounded number of them at a time.

    The slot is taken before the session exists, so waiting for one holds no
    pooled connection. Do not nest: a holder waiting for a second slot can
    deadlock with others doing the same.
    """
    try:
        await asyncio.wait_for(_heavy_query_slots.acquire(), timeout=HEAVY_QUERY_WAIT_SECONDS)
    except TimeoutError as exc:
        raise HTTPException(
            status_code=503,
            detail="The server is busy. Please try again in a moment.",
            headers={"Retry-After": "10"},
        ) from exc
    try:
        async with (session_factory or get_session_factory())() as session:
            yield session
    finally:
        _heavy_query_slots.release()
