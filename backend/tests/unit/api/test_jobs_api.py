"""Unit tests for /jobs listing and detail route contracts (no DB required)."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.infra.db import get_db, get_session_factory
from app.main import app
from app.schemas.jobs import JobListResponse, JobSummaryResponse


@pytest.fixture
async def api_client():
    async def _override_get_db():
        yield AsyncMock()

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_session_factory] = lambda: AsyncMock()
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield client
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_session_factory, None)


class TestJobsAPIRouteContract:
    """Route-level contract tests for GET /jobs and GET /jobs/{job_id}."""

    @pytest.mark.asyncio
    async def test_list_jobs_success_and_forwards_query_params(self, api_client) -> None:
        job = JobSummaryResponse(
            id=uuid4(),
            source="greenhouse",
            title="Software Engineer",
            company="TechCorp",
            location="San Francisco, CA",
            city="San Francisco",
            state="CA",
            country="USA",
            apply_url="https://example.com/apply",
            job_category="software_engineering",
            job_type="internship",
            work_mode="hybrid",
            posted_at=datetime.now(timezone.utc),
            is_active=True,
        )
        mock_service = AsyncMock()
        mock_service.search.return_value = JobListResponse(
            items=[job], total=1, page=2, page_size=50
        )

        with patch("app.api.jobs.get_job_search_service", return_value=mock_service):
            response = await api_client.get(
                "/jobs?search=python&location=remote&job_type=internship&page=2&page_size=50"
            )

        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 1
        assert data["page"] == 2
        assert data["page_size"] == 50
        assert len(data["items"]) == 1
        assert data["items"][0]["title"] == "Software Engineer"
        assert "description_text" not in data["items"][0]

        forwarded = mock_service.search.await_args.args[0]
        assert forwarded.active_only is True
        assert forwarded.search == "python"
        assert forwarded.location == "remote"
        assert forwarded.job_type == "internship"
        assert forwarded.page == 2
        assert forwarded.page_size == 50

    @pytest.mark.asyncio
    async def test_list_jobs_invalid_page_size_rejected(self, api_client) -> None:
        response = await api_client.get("/jobs?page_size=200")
        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_get_job_success_sanitizes_and_caches_response(self, api_client) -> None:
        job_id = uuid4()
        mock_cache = AsyncMock()
        mock_cache.get.return_value = None

        mock_job = MagicMock()
        mock_job.id = job_id
        mock_job.source = "greenhouse"
        mock_job.title = "Software Engineer"
        mock_job.company = "TechCorp"
        mock_job.location = "San Francisco, CA"
        mock_job.city = "San Francisco"
        mock_job.state = "CA"
        mock_job.country = "USA"
        mock_job.apply_url = "https://example.com/apply"
        mock_job.description_text = "Great job"
        mock_job.job_category = None
        mock_job.job_type = None
        mock_job.work_mode = None
        mock_job.posted_at = None
        mock_job.is_active = True

        mock_repo = AsyncMock()
        mock_repo.get_detail_by_id.return_value = mock_job

        with (
            patch("app.api.jobs.get_cache_service", return_value=mock_cache),
            patch("app.api.jobs.JobRepository", return_value=mock_repo),
        ):
            response = await api_client.get(f"/jobs/{job_id}")

        assert response.status_code == 200
        data = response.json()
        assert data["id"] == str(job_id)
        assert data["title"] == "Software Engineer"
        assert data["description_html"] == "Great job"
        assert data["description_truncated"] is False
        mock_repo.get_detail_by_id.assert_awaited_once_with(job_id)
        mock_cache.set.assert_awaited()

    @pytest.mark.asyncio
    async def test_get_job_from_cache_skips_repository(self, api_client) -> None:
        job_id = str(uuid4())
        mock_cache = AsyncMock()
        mock_cache.get.return_value = {
            "id": job_id,
            "source": "greenhouse",
            "title": "Cached Job",
            "company": "CacheCorp",
            "location": "Remote",
            "city": None,
            "state": None,
            "country": None,
            "apply_url": "https://example.com",
            "description_html": "Cached description",
            "description_truncated": False,
            "job_category": None,
            "job_type": None,
            "work_mode": None,
            "posted_at": None,
            "is_active": True,
        }

        with (
            patch("app.api.jobs.get_cache_service", return_value=mock_cache),
            patch("app.api.jobs.JobRepository") as mock_repo_class,
        ):
            response = await api_client.get(f"/jobs/{job_id}")

        assert response.status_code == 200
        assert response.json()["title"] == "Cached Job"
        mock_repo_class.assert_not_called()
