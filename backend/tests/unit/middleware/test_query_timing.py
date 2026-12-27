"""Unit tests for SQLAlchemy query timing listeners."""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.middleware.query_timing import setup_query_timing


def test_failed_queries_do_not_leak_query_start_times() -> None:
    sync_engine = create_engine("sqlite:///:memory:")
    setup_query_timing(cast(AsyncEngine, SimpleNamespace(sync_engine=sync_engine)))

    with sync_engine.connect() as conn:
        conn.execute(text("SELECT 1"))
        assert conn.info.get("query_start_time") == []

        with pytest.raises(OperationalError):
            conn.execute(text("SELECT * FROM nonexistent_table_for_timing_test"))

        assert conn.info.get("query_start_time") == []

        conn.execute(text("SELECT 2"))
        assert conn.info.get("query_start_time") == []

    sync_engine.dispose()
