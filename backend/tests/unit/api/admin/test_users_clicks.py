"""Regression tests for GET /admin/users/{user_id}/clicks (B-0012)."""

from __future__ import annotations

import inspect
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin import users as admin_users
from app.models import Admin, Job


@pytest.mark.asyncio
async def test_get_user_clicks_selects_and_returns_apply_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET /admin/users/{user_id}/clicks must select Job.apply_url and emit it."""
    user_id = uuid4()
    job_id = uuid4()
    click_id = uuid4()
    clicked_at = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)

    monkeypatch.setattr(
        admin_users,
        "_get_user_or_404",
        AsyncMock(return_value=SimpleNamespace(email="user@example.com", name="Test User")),
    )

    executed_queries = []

    class _FakeCountResult:
        def scalar_one(self) -> int:
            return 2

    class _FakeRowsResult:
        def all(self) -> list[SimpleNamespace]:
            return [
                SimpleNamespace(
                    JobClick=SimpleNamespace(
                        id=click_id,
                        job_id=job_id,
                        user_id=user_id,
                        clicked_at=clicked_at,
                        utm_source="internnexus",
                        utm_medium="web",
                        utm_campaign=None,
                    ),
                    title="Software Engineer Intern",
                    company="Acme",
                    apply_url="https://acme.example.com/apply/123",
                    email="user@example.com",
                    name="Test User",
                ),
                SimpleNamespace(
                    JobClick=SimpleNamespace(
                        id=uuid4(),
                        job_id=uuid4(),
                        user_id=user_id,
                        clicked_at=clicked_at,
                        utm_source="internnexus",
                        utm_medium=None,
                        utm_campaign=None,
                    ),
                    title="ML Intern",
                    company="Beta",
                    apply_url=None,
                    email="user@example.com",
                    name="Test User",
                ),
            ]

    async def _fake_execute(stmt):
        executed_queries.append(stmt)
        if len(executed_queries) == 1:
            return _FakeCountResult()
        return _FakeRowsResult()

    db = AsyncMock(spec=AsyncSession)
    db.execute = AsyncMock(side_effect=_fake_execute)

    endpoint = inspect.unwrap(admin_users.get_user_clicks)
    response = await endpoint(
        request=cast(Request, object()),
        user_id=user_id,
        admin=cast(Admin, SimpleNamespace(user_id=uuid4())),
        db=db,
        page=1,
        page_size=20,
    )

    # First query is the stripped count query (no users outer join or ORDER BY).
    from sqlalchemy.dialects import postgresql

    assert len(executed_queries) == 2
    count_sql = str(executed_queries[0].compile(dialect=postgresql.dialect()))
    assert "JOIN" not in count_sql
    assert "ORDER BY" not in count_sql

    # Second query is the paginated data query; verify Job.apply_url is selected and User is not joined.
    page_sql = str(executed_queries[1].compile(dialect=postgresql.dialect()))
    assert "LEFT OUTER JOIN users" not in page_sql
    selected_cols = list(executed_queries[1].selected_columns)
    assert any(
        col.table.name == Job.__tablename__ and col.name == "apply_url"
        for col in selected_cols
    )

    assert response.total == 2
    assert len(response.items) == 2
    assert response.items[0].apply_url == "https://acme.example.com/apply/123"
    assert response.items[0].user_email == "user@example.com"
    assert response.items[0].user_name == "Test User"
    assert response.items[1].apply_url is None
