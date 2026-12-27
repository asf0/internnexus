"""Shared PostgreSQL integration fixtures and transaction-isolation helpers."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

TEST_DATABASE_URL = os.getenv("PIPELINE_TEST_DATABASE_URL")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Mark every integration test and skip when PIPELINE_TEST_DATABASE_URL is unset."""
    skip_marker = pytest.mark.skipif(
        not TEST_DATABASE_URL,
        reason="PIPELINE_TEST_DATABASE_URL is not configured",
    )
    for item in items:
        item.add_marker(pytest.mark.integration)
        item.add_marker(skip_marker)


class BorrowedSession:
    """Expose one transaction-bound session without allowing helpers to close it."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def __aenter__(self) -> AsyncSession:
        return self._session

    async def __aexit__(self, _exc_type: object, _exc: object, _tb: object) -> None:
        return None

    async def close(self) -> None:
        return None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._session, name)


@pytest.fixture
def borrowed_session():
    """Return a factory wrapping an existing session in a non-closing async context manager."""
    return BorrowedSession


@pytest.fixture
def open_pg_session():
    """Return an async context manager yielding a savepoint-backed PostgreSQL session."""

    @asynccontextmanager
    async def _open(
        *,
        isolate_sql: tuple[str, ...] = (),
        require_table: str | None = None,
        require_column: tuple[str, str] | None = None,
        skip_reason: str | None = None,
    ) -> AsyncIterator[AsyncSession]:
        assert TEST_DATABASE_URL is not None
        engine = create_async_engine(TEST_DATABASE_URL)
        try:
            async with engine.connect() as connection:
                if require_table is not None:
                    migrated = await connection.scalar(
                        text("SELECT to_regclass(:tbl) IS NOT NULL"),
                        {"tbl": require_table},
                    )
                    await connection.rollback()
                    if not migrated:
                        pytest.skip(skip_reason or f"test database missing table {require_table}")
                if require_column is not None:
                    table_name, column_name = require_column
                    migrated = await connection.scalar(
                        text(
                            "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
                            "WHERE table_name = :tbl AND column_name = :col)"
                        ),
                        {"tbl": table_name, "col": column_name},
                    )
                    await connection.rollback()
                    if not migrated:
                        pytest.skip(skip_reason or f"test database missing {table_name}.{column_name}")

                transaction = await connection.begin()
                for stmt in isolate_sql:
                    await connection.execute(text(stmt))
                factory = async_sessionmaker(
                    bind=connection,
                    expire_on_commit=False,
                    join_transaction_mode="create_savepoint",
                )
                async with factory() as session:
                    yield session
                await transaction.rollback()
        finally:
            await engine.dispose()

    return _open
