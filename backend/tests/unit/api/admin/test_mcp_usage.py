"""Unit tests for admin MCP usage routes."""

from __future__ import annotations

import inspect
from datetime import date
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import Request
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin import mcp_usage as mcp_usage_module
from app.models import Admin


@pytest.mark.asyncio
async def test_get_mcp_invocation_events_handles_date_max_without_overflow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    async def fake_paginate(db, *, base_query, count_stmt, **kwargs):  # noqa: ANN001
        captured["base_query"] = base_query
        captured["count_stmt"] = count_stmt
        return SimpleNamespace(items=[], total=0, page=1, page_size=50, total_pages=1)

    monkeypatch.setattr(mcp_usage_module, "paginate", fake_paginate)
    endpoint = inspect.unwrap(mcp_usage_module.get_mcp_invocation_events)

    response = await endpoint(
        request=cast(Request, object()),
        _admin=cast(Admin, SimpleNamespace(user_id=uuid4())),
        db=cast(AsyncSession, AsyncMock()),
        date_to=date.max,
    )

    assert response.total == 0
    sql = str(captured["base_query"].compile(dialect=postgresql.dialect()))
    assert "invoked_at <" not in sql
