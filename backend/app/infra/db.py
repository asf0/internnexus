from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import TYPE_CHECKING
from weakref import WeakValueDictionary

from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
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

# Slow reads (filtered listings and location facets) at once in this process. The pool holds 5+5 connections and pgbouncer 10 for the API and the
# MCP server together, so two processes at this limit still leave some free
# for sign-ins, job pages and health checks.
MAX_CONCURRENT_HEAVY_QUERIES = 3
HEAVY_QUERY_WAIT_SECONDS = 30.0
_heavy_query_slots = asyncio.Semaphore(MAX_CONCURRENT_HEAVY_QUERIES)
# Longest one slow read may hold its slot. Filtered counts have legitimately
# taken up to 43 s in production (see "Application database role" in AGENTS.md),
# so a lower value would break searches that work today.
HEAVY_QUERY_TIMEOUT_SECONDS = 45
_QUERY_CANCELED = "57014"
# The server's 8 MB hold a bitmap of about 131,000 table pages; jobs has more.
# Past that PostgreSQL remembers whole pages only and rechecks each of their rows,
# which for a keyword search means loading every row's search vector: ten times
# the reads. 16 MB is enough for a 2 GB table. Every bitmap and sort may use this
# much in each parallel worker, and the database has 2 GB in all, so not more.
HEAVY_QUERY_WORK_MEM = "16MB"

# PostgreSQL costs a condition on jobs.search_vector like comparing two numbers.
# The text index answers it without the vector; anywhere else, each row's vector
# is loaded first, several KB kept outside the row. Unaware of that, it tested
# every job for a word that half of them contain, and ran into the timeout.
_TEXT_SEARCH_PLANNING = {
    # Bitmap scans only: they can combine the text index with those of other filters.
    "enable_seqscan": "off",
    "enable_indexscan": "off",
    # Row estimates for text are often far too low, which is what makes this one slow.
    "enable_nestloop": "off",
    # In pages; the default is 0.01. Loading a vector takes about three, but at that
    # price the planner still tests every job for a word that nine in ten contain.
    "cpu_tuple_cost": "10",
    # It charges a hash join for that too, though not a merge join, which would
    # sort all matching rows on disk to join the title matches.
    "enable_mergejoin": "off",
    # Compiling a query pays off by estimated cost, which no longer means time.
    "jit": "off",
}

# Below MAX_CONCURRENT_HEAVY_QUERIES, so no single address can hold every slot
# (somebody with two addresses, such as IPv4 and IPv6, still can). A filtered
# page load needs two: the listing and its location facet.
MAX_HEAVY_REQUESTS_PER_CLIENT = 2
_client_turns: WeakValueDictionary[str, asyncio.Semaphore] = WeakValueDictionary()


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


def heavy_request_turns(client: str) -> asyncio.Semaphore:
    """The turns one client has for requests that need slow reads (see ``get_or_compute``).

    Kept only while somebody holds or waits for one, so clients do not add up.
    """
    turns = _client_turns.get(client)
    if turns is None:
        turns = _client_turns[client] = asyncio.Semaphore(MAX_HEAVY_REQUESTS_PER_CLIENT)
    return turns


def _busy() -> HTTPException:
    return HTTPException(
        status_code=503,
        detail="The server is busy. Please try again in a moment.",
        headers={"Retry-After": "10"},
    )


@asynccontextmanager
async def heavy_query_session(
    session_factory: SessionFactory | None = None,
    *,
    text_search: bool = False,
    slots: asyncio.Semaphore | None = None,
) -> AsyncIterator[AsyncSession]:
    """Open a session for one slow read, with a bounded number of them at a time.

    The slot is taken before the session exists, so waiting for one holds no
    pooled connection. Do not nest: a holder waiting for a second slot can
    deadlock with others doing the same. A statement that exceeds
    ``HEAVY_QUERY_TIMEOUT_SECONDS`` is cancelled and reported as a 503.

    ``text_search`` is for statements with a condition on ``jobs.search_vector``.
    See ``_TEXT_SEARCH_PLANNING``. ``slots`` replaces the shared slots, for work
    that must not compete with visitors' searches and is limited in another way.
    """
    slots = slots or _heavy_query_slots
    try:
        await asyncio.wait_for(slots.acquire(), timeout=HEAVY_QUERY_WAIT_SECONDS)
    except TimeoutError as exc:
        raise _busy() from exc
    try:
        async with (session_factory or get_session_factory())() as session:
            # Transaction-local (is_local = true), so pooled connections are unaffected.
            await session.execute(
                # Planning is cheap beside these queries, and a plan cached for other
                # parameters can miss the index: some conditions of a keyword
                # search only fold away once its words are known.
                text(
                    "SELECT set_config('statement_timeout', :limit, true),"
                    " set_config('work_mem', :work_mem, true),"
                    " set_config('plan_cache_mode', 'force_custom_plan', true)"
                ),
                {"limit": f"{HEAVY_QUERY_TIMEOUT_SECONDS}s", "work_mem": HEAVY_QUERY_WORK_MEM},
            )
            if text_search:
                await session.execute(
                    select(*(func.set_config(name, value, True) for name, value in _TEXT_SEARCH_PLANNING.items()))
                )
            yield session
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) == _QUERY_CANCELED:
            raise _busy() from exc
        raise
    finally:
        slots.release()
