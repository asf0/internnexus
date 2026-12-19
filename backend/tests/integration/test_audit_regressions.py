"""Regression tests for the commit-then-read (expire_on_commit) and input-validation audit.

The test session expires ORM attributes on commit exactly like the production
session factory, so reading an instance after a commit raises MissingGreenlet
here as it did in production.
"""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Admin, AdminRole, Job, JobClick, JobSource, User
from app.services.matching.cache import get_match_cache_service
from tests.auth_helpers import oauth_sign_in

pytestmark = pytest.mark.integration


def _job(**overrides) -> Job:
    values = dict(
        id=uuid4(),
        fingerprint=f"audit-{uuid4()}",
        source=JobSource.greenhouse,
        title="Software Intern",
        company="Acme",
        location="Remote",
        apply_url="https://example.com/apply",
        description_text="desc",
        is_active=True,
        posted_at=datetime.now(timezone.utc),
    )
    values.update(overrides)
    return Job(**values)


async def _sign_in(client, db_session: AsyncSession, *, admin: bool = False) -> tuple[dict[str, str], UUID]:
    response = await oauth_sign_in(client, f"audit_{uuid4().hex[:8]}@example.com")
    assert response.status_code == 200, response.text
    user_id = UUID(response.json()["user"]["id"])
    if admin:
        db_session.add(Admin(id=uuid4(), user_id=user_id, role=AdminRole.super_admin))
        await db_session.commit()
    return {"Authorization": f"Bearer {response.json()['access_token']}"}, user_id


async def test_click_returns_apply_url_and_persists_click(client, db_session) -> None:
    job = _job()
    job_id = job.id
    db_session.add(job)
    await db_session.commit()

    response = await client.post(f"/jobs/{job_id}/click", json={"utm_medium": "m" * 50})

    assert response.status_code == 200, response.text
    assert response.json()["apply_url"].startswith("https://example.com/apply")
    assert "utm_source=internnexus" in response.json()["apply_url"]
    count = await db_session.scalar(select(func.count()).select_from(JobClick).where(JobClick.job_id == job_id))
    assert count == 1


@pytest.mark.parametrize("body", [{"utm_medium": "m" * 51}, {"utm_campaign": "c" * 101}])
async def test_click_rejects_values_longer_than_columns(client, db_session, body) -> None:
    job = _job()
    job_id = job.id
    db_session.add(job)
    await db_session.commit()

    response = await client.post(f"/jobs/{job_id}/click", json=body)

    assert response.status_code == 422


async def test_resume_delete_invalidates_match_cache_for_the_user(client, db_session) -> None:
    from app.main import app

    headers, user_id = await _sign_in(client, db_session)
    cache = AsyncMock()
    app.dependency_overrides[get_match_cache_service] = lambda: cache
    try:
        response = await client.delete("/users/me/resume", headers=headers)
    finally:
        app.dependency_overrides.pop(get_match_cache_service, None)

    assert response.status_code == 200, response.text
    cache.invalidate_user_sessions.assert_awaited_once_with(user_id)


async def test_admin_create_and_bulk_invalidate_job_caches(client, db_session) -> None:
    headers, _ = await _sign_in(client, db_session, admin=True)
    with patch("app.api.admin.jobs.invalidate_job_detail_cache", new=AsyncMock()) as invalidate:
        created = await client.post(
            "/admin/jobs",
            headers=headers,
            json={
                "title": "T",
                "company": "C",
                "location": "L",
                "apply_url": f"https://example.com/{uuid4()}",
                "description_text": "d",
            },
        )
        assert created.status_code in (200, 201), created.text
        new_id = UUID(created.json()["id"])
        invalidate.assert_awaited_once_with([new_id])

        invalidate.reset_mock()
        bulk = await client.post(
            "/admin/jobs/bulk", headers=headers, json={"job_ids": [str(new_id)], "action": "deactivate"}
        )
        assert bulk.status_code == 200, bulk.text
        invalidate.assert_awaited_once_with([new_id])


async def test_admin_update_rejects_bad_payloads_with_422(client, db_session) -> None:
    headers, _ = await _sign_in(client, db_session, admin=True)
    job = _job()
    url = f"/admin/jobs/{job.id}"
    db_session.add(job)
    await db_session.commit()

    for body in ({"job_type": "nope"}, {"title": None}, {"job_category": "x" * 101}):
        assert (await client.patch(url, headers=headers, json=body)).status_code == 422


@pytest.mark.parametrize("path", ["/admin/users?page=1000000000000000000000", "/admin/users?page=1e21"])
async def test_admin_page_out_of_range_is_422(client, db_session, path) -> None:
    headers, _ = await _sign_in(client, db_session, admin=True)
    assert (await client.get(path, headers=headers)).status_code == 422


async def test_sitemap_offset_upper_bound_is_422(client) -> None:
    response = await client.get("/jobs/sitemap-ids?offset=99999999999999999999")
    assert response.status_code == 422


@pytest.mark.parametrize(
    "path",
    ["/jobs?company=a%00b", "/jobs?location=a%00b", "/jobs?search=%00", "/jobs/filters/locations?location=a%00b"],
)
async def test_nul_bytes_in_public_filters_do_not_500(client, path) -> None:
    assert (await client.get(path)).status_code == 200


async def test_internship_filter_does_not_match_international(client, db_session) -> None:
    wanted = _job(title="Summer Intern, Data", company="Wanted Co")
    unwanted = [
        _job(title="International Sales Manager", company="Nope Co"),
        _job(title="Internal Tools Engineer", company="Nope Co"),
    ]
    db_session.add_all([wanted, *unwanted])
    await db_session.commit()

    response = await client.get("/jobs?job_type=internship&page_size=100")

    assert response.status_code == 200
    titles = {item["title"] for item in response.json()["items"]}
    assert "Summer Intern, Data" in titles
    assert not titles & {"International Sales Manager", "Internal Tools Engineer"}


async def test_hard_deleting_a_user_keeps_their_click_analytics(client, db_session) -> None:
    headers, _ = await _sign_in(client, db_session, admin=True)
    victim = User(id=uuid4(), email=f"victim_{uuid4().hex[:8]}@example.com")
    job = _job()
    victim_id, job_id = victim.id, job.id
    db_session.add_all([victim, job])
    await db_session.commit()
    db_session.add(JobClick(job_id=job_id, user_id=victim_id))
    await db_session.commit()

    response = await client.delete(f"/admin/users/{victim_id}/hard", headers=headers)
    assert response.status_code == 200, response.text

    db_session.expire_all()
    clicks = (await db_session.execute(select(JobClick).where(JobClick.job_id == job_id))).scalars().all()
    assert len(clicks) == 1
    assert clicks[0].user_id is None


def test_txt_resume_over_cap_is_rejected() -> None:
    import asyncio

    from app.services.users import pdf_extract, resume as resume_service

    too_long = ("a" * (pdf_extract.MAX_EXTRACTED_TEXT_LENGTH + 1)).encode()
    with pytest.raises(resume_service.ResumeProcessingError):
        asyncio.run(resume_service.extract_resume_text("cv.txt", too_long))
