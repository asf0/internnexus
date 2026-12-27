"""Integration tests for job click tracking and admin click analytics endpoints."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AdminRole, Job, JobClick, JobSource
from tests.auth_helpers import sign_in_user

pytestmark = pytest.mark.integration


def _make_job(*, title: str, company: str = "ClickCo", is_active: bool = True) -> Job:
    return Job(
        id=uuid4(),
        fingerprint=f"click-test-{uuid4()}",
        source=JobSource.greenhouse,
        title=title,
        company=company,
        location="Remote",
        apply_url="https://example.com/apply?job=123",
        description_text="Click tracking integration test job",
        posted_at=datetime.now(timezone.utc),
        is_active=is_active,
    )


class TestClickTrackingAndAdminRoutes:
    """Exercise POST /jobs/{id}/click and GET /admin/clicks* against PostgreSQL."""

    @pytest.mark.asyncio
    async def test_authenticated_and_anonymous_clicks_persist_and_return_utm_url(
        self, client, db_session: AsyncSession
    ) -> None:
        user = await sign_in_user(client, email_prefix="clicker", name="Click User")
        job = _make_job(title="Backend Intern")
        db_session.add(job)
        await db_session.commit()
        job_id = job.id

        anon_resp = await client.post(
            f"/jobs/{job_id}/click",
            json={"utm_medium": "listing", "utm_campaign": "spring_2026"},
        )
        assert anon_resp.status_code == 200, anon_resp.text
        anon_url = anon_resp.json()["apply_url"]
        assert "utm_source=internnexus" in anon_url
        assert "utm_medium=listing" in anon_url
        assert "utm_campaign=spring_2026" in anon_url
        assert "job=123" in anon_url

        auth_resp = await client.post(
            f"/jobs/{job_id}/click",
            headers=user.headers,
            json={"utm_medium": "detail"},
        )
        assert auth_resp.status_code == 200, auth_resp.text

        rows = list(
            (
                await db_session.execute(
                    select(JobClick)
                    .where(JobClick.job_id == job_id)
                    .order_by(JobClick.clicked_at.asc())
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 2
        assert rows[0].user_id is None
        assert rows[0].utm_source == "internnexus"
        assert rows[0].utm_medium == "listing"
        assert rows[0].utm_campaign == "spring_2026"
        assert rows[0].ip_hash is not None
        assert rows[1].user_id == user.user_id
        assert rows[1].utm_medium == "detail"

    @pytest.mark.asyncio
    async def test_admin_click_endpoints_require_admin_role(
        self, client, db_session: AsyncSession
    ) -> None:
        regular_user = await sign_in_user(client, email_prefix="nonadmin")

        for path in ("/admin/clicks", "/admin/clicks/stats"):
            unauth = await client.get(path)
            assert unauth.status_code in (401, 403)
            forbidden = await client.get(path, headers=regular_user.headers)
            assert forbidden.status_code == 403

    @pytest.mark.asyncio
    async def test_admin_list_clicks_filters_by_job_and_paginates(
        self, client, db_session: AsyncSession
    ) -> None:
        admin = await sign_in_user(
            client, db_session, role=AdminRole.admin, email_prefix="clickadmin", name="Admin"
        )
        clicker = await sign_in_user(client, email_prefix="clicker", name="Clicker")
        job_a = _make_job(title="Role Alpha", company="AlphaCo")
        job_b = _make_job(title="Role Beta", company="BetaCo")
        db_session.add_all([job_a, job_b])
        await db_session.commit()
        job_a_id, job_b_id = job_a.id, job_b.id

        for medium in ("card", "detail", "search"):
            resp = await client.post(
                f"/jobs/{job_a_id}/click",
                headers=clicker.headers,
                json={"utm_medium": medium},
            )
            assert resp.status_code == 200
        resp_b = await client.post(f"/jobs/{job_b_id}/click", json={"utm_medium": "other"})
        assert resp_b.status_code == 200

        page1 = await client.get(
            f"/admin/clicks?job_id={job_a_id}&page=1&page_size=2",
            headers=admin.headers,
        )
        assert page1.status_code == 200, page1.text
        data1 = page1.json()
        assert data1["total"] == 3
        assert data1["page"] == 1
        assert data1["page_size"] == 2
        assert data1["total_pages"] == 2
        assert len(data1["items"]) == 2
        assert all(item["job_id"] == str(job_a_id) for item in data1["items"])
        assert all(item["job_title"] == "Role Alpha" for item in data1["items"])
        assert all(item["company"] == "AlphaCo" for item in data1["items"])
        assert all(item["user_email"] == clicker.email for item in data1["items"])

        page2 = await client.get(
            f"/admin/clicks?job_id={job_a_id}&page=2&page_size=2",
            headers=admin.headers,
        )
        assert page2.status_code == 200, page2.text
        assert len(page2.json()["items"]) == 1

    @pytest.mark.asyncio
    async def test_admin_click_stats_and_date_endpoints_reflect_recorded_clicks(
        self, client, db_session: AsyncSession
    ) -> None:
        admin = await sign_in_user(
            client, db_session, role=AdminRole.admin, email_prefix="statsadmin"
        )
        clicker = await sign_in_user(client, email_prefix="statsuser")
        job = _make_job(title="Stats Role", company="StatsCo")
        db_session.add(job)
        await db_session.commit()
        job_id = job.id

        before = (await client.get("/admin/clicks/stats", headers=admin.headers)).json()

        r1 = await client.post(
            f"/jobs/{job_id}/click",
            headers=clicker.headers,
            json={"utm_medium": "stats_med", "utm_campaign": "stats_camp"},
        )
        r2 = await client.post(f"/jobs/{job_id}/click", json={"utm_medium": "stats_med"})
        assert r1.status_code == 200
        assert r2.status_code == 200

        stats_resp = await client.get("/admin/clicks/stats", headers=admin.headers)
        assert stats_resp.status_code == 200, stats_resp.text
        after = stats_resp.json()

        assert after["total_clicks"] == before["total_clicks"] + 2
        assert after["authenticated_clicks_total"] == before["authenticated_clicks_total"] + 1
        assert after["anonymous_clicks_total"] == before["anonymous_clicks_total"] + 1
        assert after["clicks_today"] == before["clicks_today"] + 2
        assert after["clicks_last_24h"] == before["clicks_last_24h"] + 2
        assert len(after["clicks_by_hour_today"]) == 24
        assert len(after["daily_breakdown_14d"]) == 14

        by_day = await client.get("/admin/clicks/by-day?days=7", headers=admin.headers)
        assert by_day.status_code == 200
        assert len(by_day.json()) == 7

        today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        by_date = await client.get(f"/admin/clicks/date/{today_str}", headers=admin.headers)
        assert by_date.status_code == 200
        assert by_date.json()["total_clicks"] >= 2

        bad_date = await client.get("/admin/clicks/date/not-a-date", headers=admin.headers)
        assert bad_date.status_code == 400
