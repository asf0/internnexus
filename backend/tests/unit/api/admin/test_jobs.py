"""Unit tests for admin job creation and update invariants."""

from __future__ import annotations

import inspect
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException, Request
from internnexus_core.text import clean_job_description, embedding_input_hash, job_embedding_text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin import jobs as admin_jobs
from app.models import Admin, Job, JobSource
from app.schemas.admin import AdminJobCreateRequest, AdminJobUpdateRequest


def _make_job(**overrides: object) -> Job:
    defaults: dict[str, object] = {
        "id": uuid4(),
        "fingerprint": "fp-1",
        "source": JobSource.manual,
        "title": "Software Intern",
        "company": "Acme",
        "location": "San Francisco, CA",
        "city": "San Francisco",
        "state": "California",
        "country": "United States",
        "apply_url": "https://example.com/apply",
        "description_text": "Original description",
        "description_embedding": [0.1] * 4,
        "embedding_input_hash": embedding_input_hash(job_embedding_text("Software Intern", "Original description")),
        "embedding_skip_reason": "embedding_permanent_error",
        "embedding_skipped_at": datetime.now(timezone.utc),
        "job_category": "Software Engineering",
        "classification_failures": 2,
        "posted_at": datetime.now(timezone.utc),
        "is_active": True,
    }
    defaults.update(overrides)
    return Job(**defaults)


@pytest.mark.asyncio
async def test_create_job_sanitizes_text_and_sets_embedding_input_hash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    added: list[object] = []

    class _FakeDb:
        def add(self, obj: object) -> None:
            added.append(obj)

        async def execute(self, _stmt: object) -> object:
            return SimpleNamespace(scalar_one_or_none=lambda: None)

        async def flush(self) -> None:
            for obj in added:
                if isinstance(obj, Job) and obj.id is None:
                    obj.id = uuid4()

        async def refresh(self, _obj: object) -> None:
            pass

    monkeypatch.setattr(admin_jobs, "_add_admin_audit_log", AsyncMock())
    monkeypatch.setattr(admin_jobs, "commit_or_500", AsyncMock())
    monkeypatch.setattr(admin_jobs, "invalidate_job_detail_cache", AsyncMock())

    endpoint = inspect.unwrap(admin_jobs.create_job)
    payload = AdminJobCreateRequest(
        title="Backend\x00 Intern\x07",
        company="Acme\x00 Corp",
        location="Remote\x00",
        apply_url="https://example.com/jobs/1\x00",
        description_text='<p style="color:red">Build &amp; ship\x00</p>',
        job_category="Software\x00 Engineering",
    )

    response = await endpoint(
        request=cast(Request, object()),
        data=payload,
        admin=cast(Admin, SimpleNamespace(user_id=uuid4())),
        db=cast(AsyncSession, _FakeDb()),
    )

    job = next(obj for obj in added if isinstance(obj, Job))
    expected_desc = clean_job_description('<p style="color:red">Build &amp; ship\x00</p>')
    assert job.title == "Backend Intern"
    assert job.company == "Acme Corp"
    assert job.location == "Remote"
    assert job.apply_url == "https://example.com/jobs/1"
    assert job.description_text == expected_desc
    assert job.job_category == "Software Engineering"
    assert job.embedding_input_hash == embedding_input_hash(
        job_embedding_text("Backend Intern", expected_desc)
    )
    assert response.title == "Backend Intern"


@pytest.mark.asyncio
async def test_create_job_rejects_control_char_only_required_field(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    endpoint = inspect.unwrap(admin_jobs.create_job)
    payload = AdminJobCreateRequest(
        title="\x00",
        company="Acme",
        location="Remote",
        apply_url="https://example.com/apply",
        description_text="Valid description",
    )

    with pytest.raises(HTTPException) as exc_info:
        await endpoint(
            request=cast(Request, object()),
            data=payload,
            admin=cast(Admin, SimpleNamespace(user_id=uuid4())),
            db=cast(AsyncSession, AsyncMock()),
        )

    assert exc_info.value.status_code == 400
    assert "title" in str(exc_info.value.detail)


@pytest.mark.asyncio
async def test_update_job_invalidates_derived_fields_on_title_and_location_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job = _make_job()
    db = AsyncMock()
    db.execute = AsyncMock(return_value=MagicMock(scalar=lambda: 0))
    db.refresh = AsyncMock()

    monkeypatch.setattr(admin_jobs, "_get_job_or_404", AsyncMock(return_value=job))
    monkeypatch.setattr(admin_jobs, "_add_admin_audit_log", AsyncMock())
    monkeypatch.setattr(admin_jobs, "commit_or_500", AsyncMock())
    monkeypatch.setattr(admin_jobs, "invalidate_job_detail_cache", AsyncMock())

    endpoint = inspect.unwrap(admin_jobs.update_job)
    await endpoint(
        request=cast(Request, object()),
        job_id=job.id,
        update_data=AdminJobUpdateRequest(title="ML\x00 Engineer", location="New York,\x00 NY"),
        admin=cast(Admin, SimpleNamespace(user_id=uuid4())),
        db=cast(AsyncSession, db),
    )

    assert job.title == "ML Engineer"
    assert job.location == "New York, NY"
    assert (job.city, job.state, job.country) == (None, None, None)
    assert job.description_embedding is None
    assert job.embedding_input_hash == embedding_input_hash(
        job_embedding_text("ML Engineer", job.description_text)
    )
    assert job.embedding_skip_reason is None
    assert job.embedding_skipped_at is None
    assert job.job_category is None
    assert job.classification_failures == 0


@pytest.mark.asyncio
async def test_update_job_keeps_explicit_category_when_title_also_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job = _make_job()
    db = AsyncMock()
    db.execute = AsyncMock(return_value=MagicMock(scalar=lambda: 0))
    db.refresh = AsyncMock()

    monkeypatch.setattr(admin_jobs, "_get_job_or_404", AsyncMock(return_value=job))
    monkeypatch.setattr(admin_jobs, "_add_admin_audit_log", AsyncMock())
    monkeypatch.setattr(admin_jobs, "commit_or_500", AsyncMock())
    monkeypatch.setattr(admin_jobs, "invalidate_job_detail_cache", AsyncMock())

    endpoint = inspect.unwrap(admin_jobs.update_job)
    await endpoint(
        request=cast(Request, object()),
        job_id=job.id,
        update_data=AdminJobUpdateRequest(title="Data Analyst", job_category="Data Science"),
        admin=cast(Admin, SimpleNamespace(user_id=uuid4())),
        db=cast(AsyncSession, db),
    )

    assert job.job_category == "Data Science"
    assert job.description_embedding is None
    # Unchanged location preserves parsed city/state/country.
    assert (job.city, job.state, job.country) == ("San Francisco", "California", "United States")


@pytest.mark.asyncio
async def test_list_jobs_short_circuits_when_offset_reaches_total() -> None:
    db = AsyncMock()
    db.execute = AsyncMock(return_value=MagicMock(scalar_one=lambda: 0))

    endpoint = inspect.unwrap(admin_jobs.list_jobs)
    response = await endpoint(
        request=cast(Request, object()),
        admin=cast(Admin, SimpleNamespace(user_id=uuid4())),
        db=cast(AsyncSession, db),
        page=1,
        page_size=20,
    )

    assert response.items == []
    assert response.total == 0
    assert db.execute.await_count == 1
