"""Admin take-downs are remembered, and account actions leave no email in the audit log."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Admin, AdminAuditLog, AdminRole, Job, JobSource, User
from tests.auth_helpers import oauth_sign_in

pytestmark = pytest.mark.integration


@pytest.fixture
async def headers(client, db_session: AsyncSession) -> dict[str, str]:
    signed_in = (await oauth_sign_in(client, f"admin_{uuid4().hex[:8]}@example.com")).json()
    db_session.add(Admin(id=uuid4(), user_id=signed_in["user"]["id"], role=AdminRole.super_admin))
    await db_session.commit()
    return {"Authorization": f"Bearer {signed_in['access_token']}"}


@pytest.fixture
async def job_url(db_session: AsyncSession) -> str:
    job_id = uuid4()
    db_session.add(
        Job(
            id=job_id,
            fingerprint=f"hidden-{job_id}",
            source=JobSource.greenhouse,
            title="Engineer",
            company="Acme",
            location="Berlin",
            apply_url="https://example.com/apply",
            description_text="desc",
            is_active=True,
            posted_at=datetime.now(timezone.utc),
        )
    )
    await db_session.commit()
    return f"/admin/jobs/{job_id}"


async def _state(client, headers, job_url) -> tuple[bool, bool]:
    body = (await client.get(job_url, headers=headers)).json()
    return body["is_active"], body["admin_hidden_at"] is not None


async def test_single_take_down_and_reactivation(client, headers, job_url) -> None:
    assert (await client.delete(job_url, headers=headers)).status_code == 200
    assert await _state(client, headers, job_url) == (False, True)

    assert (await client.patch(job_url, headers=headers, json={"is_active": True})).status_code == 200
    assert await _state(client, headers, job_url) == (True, False)

    assert (await client.patch(job_url, headers=headers, json={"is_active": False})).status_code == 200
    assert await _state(client, headers, job_url) == (False, True)


@pytest.mark.parametrize("action", ["deactivate", "delete"])
async def test_bulk_take_down_and_reactivation(client, headers, job_url, action) -> None:
    async def bulk(name: str) -> None:
        body = {"job_ids": [job_url.rsplit("/", 1)[1]], "action": name}
        assert (await client.post("/admin/jobs/bulk", headers=headers, json=body)).status_code == 200

    await bulk(action)
    assert await _state(client, headers, job_url) == (False, True)
    await bulk("activate")
    assert await _state(client, headers, job_url) == (True, False)


async def test_editing_a_job_the_pipeline_retired_is_not_a_take_down(client, db_session, headers, job_url) -> None:
    job = (await db_session.execute(select(Job).where(Job.fingerprint == f"hidden-{job_url[-36:]}"))).scalar_one()
    job.is_active = False
    await db_session.commit()

    response = await client.patch(job_url, headers=headers, json={"title": "Edited", "is_active": False})

    assert response.status_code == 200, response.text
    assert await _state(client, headers, job_url) == (False, False)


async def test_account_deactivation_and_reactivation_do_not_log_the_email(client, db_session, headers) -> None:
    user_id, email = uuid4(), f"private_{uuid4().hex[:8]}@example.com"
    db_session.add(User(id=user_id, email=email))
    await db_session.commit()

    assert (await client.post(f"/admin/users/{user_id}/deactivate", headers=headers)).status_code == 200
    assert (await client.post(f"/admin/users/{user_id}/reactivate", headers=headers)).status_code == 200

    rows = (await db_session.execute(select(AdminAuditLog).where(AdminAuditLog.target_id == user_id))).scalars().all()
    assert {row.action for row in rows} == {"user.deactivate", "user.reactivate"}
    assert all(email not in str(row.metadata_) for row in rows)
