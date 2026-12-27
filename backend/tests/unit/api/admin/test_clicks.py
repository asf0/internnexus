"""Unit tests for job click tracking endpoint.

Tests cover:
- Click tracking for authenticated and anonymous users
- Job validation (active/inactive/non-existent)
- UTM parameter handling and boundary validation
- IP hashing for privacy
- Request metadata capture
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.jobs import (
    ClickRequest,
    _hash_client_ip,
    get_db,
    get_optional_user,
    router,
)
from app.models import Job, JobClick, JobSource, User


# =============================================================================
# FIXTURES & HELPERS
# =============================================================================


@pytest.fixture
def app(mock_db_session):
    """Create a FastAPI app with the jobs router."""
    app = FastAPI()
    app.include_router(router)
    app.state.optional_user = None

    async def _override_get_db():
        yield mock_db_session

    async def _override_get_optional_user():
        return app.state.optional_user

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_optional_user] = _override_get_optional_user

    yield app
    app.dependency_overrides.clear()


@pytest.fixture
def mock_db_session():
    """Create a mock database session."""
    session = AsyncMock(spec=AsyncSession)
    session.add = MagicMock()
    session.commit = AsyncMock()
    session.rollback = AsyncMock()
    return session


@pytest.fixture
def mock_active_job():
    """Create a mock active job."""
    job = MagicMock(spec=Job)
    job.id = uuid4()
    job.title = "Software Engineer Intern"
    job.company = "TechCorp"
    job.location = "San Francisco, CA"
    job.apply_url = "https://example.com/apply?job=123"
    job.is_active = True
    job.source = JobSource.greenhouse
    return job


@pytest.fixture
def mock_inactive_job():
    """Create a mock inactive job."""
    job = MagicMock(spec=Job)
    job.id = uuid4()
    job.title = "Closed Position"
    job.company = "OldCorp"
    job.location = "Remote"
    job.apply_url = "https://example.com/apply?job=456"
    job.is_active = False
    job.source = JobSource.lever
    return job


@pytest.fixture
def mock_authenticated_user():
    """Create a mock authenticated user."""
    user = MagicMock(spec=User)
    user.id = uuid4()
    user.email = "test@example.com"
    user.name = "Test User"
    return user


async def _post_click(
    app: FastAPI,
    job_id: UUID,
    *,
    repo_job: Any,
    user: Any = None,
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
):
    """POST /jobs/{job_id}/click with JobRepository stubbed."""
    app.state.optional_user = user
    mock_repo = AsyncMock()
    mock_repo.get_by_id = AsyncMock(return_value=repo_job)

    with patch("app.api.jobs.JobRepository", return_value=mock_repo):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.post(
                f"/jobs/{job_id}/click",
                json={} if payload is None else payload,
                headers=headers,
            )


# =============================================================================
# UNIT TESTS - Click Tracking Success Cases
# =============================================================================


class TestClickTrackingSuccess:
    """Tests for successful click tracking scenarios."""

    @pytest.mark.asyncio
    async def test_click_tracking_authenticated_user_success(
        self, app, mock_db_session, mock_active_job, mock_authenticated_user
    ):
        response = await _post_click(
            app,
            mock_active_job.id,
            repo_job=mock_active_job,
            user=mock_authenticated_user,
            headers={
                "X-Forwarded-For": "192.168.1.100",
                "User-Agent": "TestAgent/1.0",
                "Referer": "https://test.com",
            },
        )

        assert response.status_code == 200
        data = response.json()
        assert data["job_id"] == str(mock_active_job.id)
        assert "utm_source=internnexus" in data["apply_url"]

        mock_db_session.add.assert_called_once()
        added_click = mock_db_session.add.call_args[0][0]
        assert isinstance(added_click, JobClick)
        assert added_click.job_id == mock_active_job.id
        assert added_click.user_id == mock_authenticated_user.id
        mock_db_session.commit.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_click_tracking_anonymous_user_success(
        self, app, mock_db_session, mock_active_job
    ):
        response = await _post_click(
            app,
            mock_active_job.id,
            repo_job=mock_active_job,
            headers={
                "X-Forwarded-For": "192.168.1.100",
                "User-Agent": "TestAgent/1.0",
            },
        )

        assert response.status_code == 200
        assert response.json()["job_id"] == str(mock_active_job.id)

        mock_db_session.add.assert_called_once()
        added_click = mock_db_session.add.call_args[0][0]
        assert isinstance(added_click, JobClick)
        assert added_click.job_id == mock_active_job.id
        assert added_click.user_id is None
        mock_db_session.commit.assert_awaited_once()


# =============================================================================
# UNIT TESTS - Click Tracking Error Cases
# =============================================================================


class TestClickTrackingErrors:
    """Tests for click tracking error scenarios."""

    @pytest.mark.asyncio
    async def test_click_tracking_nonexistent_job_returns_404(self, app, mock_db_session):
        response = await _post_click(app, uuid4(), repo_job=None)

        assert response.status_code == 404
        assert response.json()["detail"] == "Job not found"
        mock_db_session.add.assert_not_called()
        mock_db_session.commit.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_click_tracking_inactive_job_returns_404(
        self, app, mock_db_session, mock_inactive_job
    ):
        response = await _post_click(app, mock_inactive_job.id, repo_job=mock_inactive_job)

        assert response.status_code == 404
        assert response.json()["detail"] == "Job not found"
        mock_db_session.add.assert_not_called()
        mock_db_session.commit.assert_not_awaited()


# =============================================================================
# UNIT TESTS - UTM Parameters
# =============================================================================


class TestUTMParameters:
    """Tests for UTM parameter handling."""

    @pytest.mark.asyncio
    async def test_unset_utm_params_omitted_and_existing_query_preserved(
        self, app, mock_active_job
    ):
        response = await _post_click(app, mock_active_job.id, repo_job=mock_active_job)

        assert response.status_code == 200
        apply_url = response.json()["apply_url"]
        assert "job=123" in apply_url
        assert "utm_source=internnexus" in apply_url
        assert "utm_medium=" not in apply_url
        assert "utm_campaign=" not in apply_url

    @pytest.mark.asyncio
    async def test_custom_utm_params_from_request_body_included(
        self, app, mock_db_session, mock_active_job
    ):
        custom_medium = "email"
        custom_campaign = "summer_2024_newsletter"

        response = await _post_click(
            app,
            mock_active_job.id,
            repo_job=mock_active_job,
            payload={"utm_medium": custom_medium, "utm_campaign": custom_campaign},
        )

        assert response.status_code == 200
        apply_url = response.json()["apply_url"]
        assert "utm_source=internnexus" in apply_url
        assert f"utm_medium={custom_medium}" in apply_url
        assert f"utm_campaign={custom_campaign}" in apply_url

        added_click = mock_db_session.add.call_args[0][0]
        assert added_click.utm_source == "internnexus"
        assert added_click.utm_medium == custom_medium
        assert added_click.utm_campaign == custom_campaign


# =============================================================================
# UNIT TESTS - IP Hashing
# =============================================================================


class TestIPHashing:
    """Tests for IP address hashing for privacy."""

    @pytest.mark.asyncio
    async def test_ip_is_hashed_not_stored_plain_text(
        self, app, mock_db_session, mock_active_job
    ):
        client_ip = "127.0.0.1"
        expected_hash = _hash_client_ip(client_ip)

        response = await _post_click(
            app,
            mock_active_job.id,
            repo_job=mock_active_job,
            headers={"X-Forwarded-For": client_ip},
        )

        assert response.status_code == 200
        added_click = mock_db_session.add.call_args[0][0]
        assert added_click.ip_hash == expected_hash
        assert added_click.ip_hash != client_ip
        assert len(added_click.ip_hash) == 16

    @pytest.mark.asyncio
    async def test_ip_hash_is_consistent_for_same_ip(
        self, app, mock_db_session, mock_active_job
    ):
        client_ip = "127.0.0.1"

        first = await _post_click(
            app,
            mock_active_job.id,
            repo_job=mock_active_job,
            headers={"X-Forwarded-For": client_ip},
        )
        second = await _post_click(
            app,
            mock_active_job.id,
            repo_job=mock_active_job,
            headers={"X-Forwarded-For": client_ip},
        )

        assert first.status_code == 200
        assert second.status_code == 200
        assert mock_db_session.add.call_count == 2
        click1 = mock_db_session.add.call_args_list[0][0][0]
        click2 = mock_db_session.add.call_args_list[1][0][0]
        assert click1.ip_hash == click2.ip_hash == _hash_client_ip(client_ip)


# =============================================================================
# UNIT TESTS - Request Metadata
# =============================================================================


class TestRequestMetadata:
    """Tests for capturing request metadata."""

    @pytest.mark.asyncio
    async def test_user_agent_captured(self, app, mock_db_session, mock_active_job):
        user_agent = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"
        response = await _post_click(
            app,
            mock_active_job.id,
            repo_job=mock_active_job,
            headers={"User-Agent": user_agent},
        )

        assert response.status_code == 200
        added_click = mock_db_session.add.call_args[0][0]
        assert added_click.user_agent == user_agent

    @pytest.mark.asyncio
    async def test_referer_captured(self, app, mock_db_session, mock_active_job):
        referer = "https://internnexus.com/jobs?search=engineer"
        response = await _post_click(
            app,
            mock_active_job.id,
            repo_job=mock_active_job,
            headers={"Referer": referer},
        )

        assert response.status_code == 200
        added_click = mock_db_session.add.call_args[0][0]
        assert added_click.referer == referer

    @pytest.mark.asyncio
    async def test_long_user_agent_truncated(self, app, mock_db_session, mock_active_job):
        long_user_agent = "A" * 600
        response = await _post_click(
            app,
            mock_active_job.id,
            repo_job=mock_active_job,
            headers={"User-Agent": long_user_agent},
        )

        assert response.status_code == 200
        added_click = mock_db_session.add.call_args[0][0]
        assert len(added_click.user_agent) == 500
        assert added_click.user_agent == long_user_agent[:500]

    @pytest.mark.asyncio
    async def test_long_referer_truncated(self, app, mock_db_session, mock_active_job):
        long_referer = "https://example.com/" + "a" * 600
        response = await _post_click(
            app,
            mock_active_job.id,
            repo_job=mock_active_job,
            headers={"Referer": long_referer},
        )

        assert response.status_code == 200
        added_click = mock_db_session.add.call_args[0][0]
        assert len(added_click.referer) == 500


# =============================================================================
# UNIT TESTS - ClickRequest Validation
# =============================================================================


class TestClickRequestValidation:
    """Boundary validation tests for ClickRequest."""

    def test_accepts_max_length_utm_fields(self) -> None:
        req = ClickRequest(utm_medium="m" * 50, utm_campaign="c" * 100)
        assert req.utm_medium == "m" * 50
        assert req.utm_campaign == "c" * 100

    def test_rejects_oversized_utm_medium(self) -> None:
        with pytest.raises(ValidationError):
            ClickRequest(utm_medium="m" * 51)

    def test_rejects_oversized_utm_campaign(self) -> None:
        with pytest.raises(ValidationError):
            ClickRequest(utm_campaign="c" * 101)


@pytest.mark.asyncio
async def test_admin_click_analytics_group_by_utc_timezone() -> None:
    """Hourly and daily SQL groupings must convert clicked_at to UTC explicitly."""
    import inspect
    from types import SimpleNamespace
    from typing import cast

    from fastapi import Request
    from sqlalchemy.dialects import postgresql

    from app.api.admin import clicks as admin_clicks
    from app.models import Admin

    captured_sql: list[str] = []

    class _CapturingDb:
        async def execute(self, stmt: object) -> object:
            sql = str(stmt.compile(dialect=postgresql.dialect()))  # type: ignore[attr-defined]
            captured_sql.append(sql)
            return SimpleNamespace(
                one=lambda: SimpleNamespace(
                    total_clicks=0,
                    clicks_today=0,
                    clicks_this_week=0,
                    clicks_this_month=0,
                    authenticated_clicks_total=0,
                    unique_users_total=0,
                    unique_jobs_total=0,
                    clicks_last_24h=0,
                    unique_jobs=0,
                    unique_users=0,
                    anonymous_clicks=0,
                ),
                all=lambda: [],
                scalar=lambda: 0,
            )

    admin = cast(Admin, SimpleNamespace(user_id=uuid4()))
    req = cast(Request, object())
    db = cast(AsyncSession, _CapturingDb())

    await inspect.unwrap(admin_clicks.get_click_stats)(request=req, _admin=admin, db=db)
    await inspect.unwrap(admin_clicks.get_clicks_by_day)(request=req, _admin=admin, db=db, days=7)
    await inspect.unwrap(admin_clicks.get_clicks_by_date)(
        request=req, date="2026-10-15", _admin=admin, db=db
    )

    hour_queries = [sql for sql in captured_sql if "EXTRACT(hour FROM" in sql]
    date_queries = [sql for sql in captured_sql if "date(" in sql]
    assert len(hour_queries) == 2
    assert len(date_queries) == 2
    for sql in [*hour_queries, *date_queries]:
        assert "timezone(" in sql and "job_clicks.clicked_at)" in sql

    # get_clicks_by_date executes only 3 queries total (1 batched aggregate + 1 hourly + 1 top_jobs).
    captured_sql.clear()
    await inspect.unwrap(admin_clicks.get_clicks_by_date)(
        request=req, date="2026-10-15", _admin=admin, db=db
    )
    assert len(captured_sql) == 3
