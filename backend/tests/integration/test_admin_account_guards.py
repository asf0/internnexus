"""Account lifecycle guards: deactivation, the last super admin, deletion and export."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Admin,
    AdminAuditLog,
    AdminRole,
    Job,
    JobClick,
    JobSource,
    MCPApiKey,
    MCPInvocation,
    Session,
    User,
)
from tests.auth_helpers import oauth_sign_in

pytestmark = pytest.mark.integration


async def _sign_in(
    client, db_session: AsyncSession, *, role: AdminRole | None = None
) -> tuple[dict[str, str], UUID]:
    response = await oauth_sign_in(client, f"guard_{uuid4().hex[:8]}@example.com")
    assert response.status_code == 200, response.text
    user_id = UUID(response.json()["user"]["id"])
    if role is not None:
        db_session.add(Admin(id=uuid4(), user_id=user_id, role=role))
        await db_session.commit()
    return {"Authorization": f"Bearer {response.json()['access_token']}"}, user_id


async def _audit_rows(db_session: AsyncSession, action: str) -> list[AdminAuditLog]:
    db_session.expire_all()
    return list(
        (await db_session.execute(select(AdminAuditLog).where(AdminAuditLog.action == action))).scalars().all()
    )


async def test_deactivation_ends_sessions_and_api_keys_for_good(client, db_session) -> None:
    admin_headers, _ = await _sign_in(client, db_session, role=AdminRole.super_admin)
    user_headers, user_id = await _sign_in(client, db_session)
    db_session.add(
        MCPApiKey(
            user_id=user_id,
            name="k",
            key_hash=hashlib.sha256(uuid4().bytes).hexdigest(),
            key_prefix="inx_test",
            expires_at=datetime.now(timezone.utc) + timedelta(days=30),
        )
    )
    await db_session.commit()
    assert (await client.get("/users/me", headers=user_headers)).status_code == 200

    response = await client.post(f"/admin/users/{user_id}/deactivate", headers=admin_headers)
    assert response.status_code == 200, response.text

    db_session.expire_all()
    sessions = await db_session.scalar(select(func.count()).select_from(Session).where(Session.user_id == user_id))
    assert sessions == 0
    key = (await db_session.execute(select(MCPApiKey).where(MCPApiKey.user_id == user_id))).scalar_one()
    assert key.revoked_at is not None

    # Reactivation used to revive the old login and API key.
    response = await client.post(f"/admin/users/{user_id}/reactivate", headers=admin_headers)
    assert response.status_code == 200, response.text
    assert (await client.get("/users/me", headers=user_headers)).status_code == 401
    db_session.expire_all()
    key = (await db_session.execute(select(MCPApiKey).where(MCPApiKey.user_id == user_id))).scalar_one()
    assert key.revoked_at is not None


async def test_the_only_super_admin_cannot_demote_or_delete_themselves(client, db_session) -> None:
    headers, user_id = await _sign_in(client, db_session, role=AdminRole.super_admin)

    demote = await client.post(f"/admin/users/{user_id}/grant-admin", headers=headers, json={"role": "admin"})
    assert demote.status_code == 409, demote.text

    delete = await client.delete("/users/me", headers=headers)
    assert delete.status_code == 409, delete.text

    db_session.expire_all()
    admin = (await db_session.execute(select(Admin).where(Admin.user_id == user_id))).scalar_one()
    assert admin.role == AdminRole.super_admin
    user = await db_session.get(User, user_id)
    assert user.is_deleted is False
    assert (await client.get("/admin/me", headers=headers)).status_code == 200


async def test_a_deactivated_super_admin_does_not_count_as_remaining(client, db_session) -> None:
    headers, user_id = await _sign_in(client, db_session, role=AdminRole.super_admin)
    _, other_id = await _sign_in(client, db_session, role=AdminRole.super_admin)
    assert (await client.post(f"/admin/users/{other_id}/deactivate", headers=headers)).status_code == 200

    demote = await client.post(f"/admin/users/{user_id}/grant-admin", headers=headers, json={"role": "admin"})

    assert demote.status_code == 409, demote.text


async def test_super_admin_can_step_down_when_another_remains(client, db_session) -> None:
    headers, user_id = await _sign_in(client, db_session, role=AdminRole.super_admin)
    other_headers, other_id = await _sign_in(client, db_session, role=AdminRole.super_admin)

    revoke = await client.delete(f"/admin/users/{other_id}/revoke-admin", headers=headers)
    assert revoke.status_code == 200, revoke.text
    assert (await client.get("/admin/me", headers=other_headers)).status_code == 403

    # Now the only one again.
    demote = await client.post(f"/admin/users/{user_id}/grant-admin", headers=headers, json={"role": "admin"})
    assert demote.status_code == 409, demote.text


async def test_self_deletion_unlinks_history_and_removes_the_admin_row(client, db_session) -> None:
    await _sign_in(client, db_session, role=AdminRole.super_admin)  # another super admin remains
    headers, user_id = await _sign_in(client, db_session, role=AdminRole.super_admin)
    job = Job(
        id=uuid4(),
        fingerprint=f"guard-{uuid4()}",
        source=JobSource.greenhouse,
        title="Intern",
        company="Acme",
        location="Remote",
        apply_url="https://example.com/apply",
        description_text="d",
        is_active=True,
        posted_at=datetime.now(timezone.utc),
    )
    job_id = job.id
    db_session.add(job)
    user = await db_session.get(User, user_id)
    user.notes = "admin-written note about this person"
    await db_session.commit()
    db_session.add_all(
        [JobClick(job_id=job_id, user_id=user_id), MCPInvocation(user_id=user_id, tool_name="search_jobs", success=True, duration_ms=1)]
    )
    await db_session.commit()

    response = await client.delete("/users/me", headers=headers)
    assert response.status_code == 200, response.text

    db_session.expire_all()
    user = await db_session.get(User, user_id)
    assert user.is_deleted is True
    assert user.notes is None
    assert user.email.endswith("@deleted.invalid")
    assert (await db_session.scalar(select(func.count()).select_from(Admin).where(Admin.user_id == user_id))) == 0
    click = (await db_session.execute(select(JobClick).where(JobClick.job_id == job_id))).scalar_one()
    assert click.user_id is None  # kept for analytics, no longer tied to the person
    linked = await db_session.scalar(
        select(func.count()).select_from(MCPInvocation).where(MCPInvocation.user_id == user_id)
    )
    assert linked == 0


async def test_user_export_is_audited(client, db_session) -> None:
    headers, admin_id = await _sign_in(client, db_session, role=AdminRole.admin)
    before = len(await _audit_rows(db_session, "user.export"))

    response = await client.get("/admin/users/export", headers=headers)

    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    assert "guard_" in response.text  # rows were written before the audit commit
    rows = await _audit_rows(db_session, "user.export")
    assert len(rows) == before + 1
    newest = max(rows, key=lambda row: row.created_at)
    assert newest.actor_user_id == admin_id
    assert newest.metadata_["rows"] >= 1


async def test_hard_delete_audit_row_keeps_no_email(client, db_session) -> None:
    headers, _ = await _sign_in(client, db_session, role=AdminRole.super_admin)
    email = f"gone_{uuid4().hex[:8]}@example.com"
    victim = User(id=uuid4(), email=email)
    victim_id = victim.id
    db_session.add(victim)
    await db_session.commit()

    response = await client.delete(f"/admin/users/{victim_id}/hard", headers=headers)
    assert response.status_code == 200, response.text

    rows = [row for row in await _audit_rows(db_session, "user.hard_delete") if row.target_id == victim_id]
    assert len(rows) == 1
    assert email not in str(rows[0].metadata_)


async def test_admin_job_create_losing_the_duplicate_race_is_a_400(client, db_session, monkeypatch) -> None:
    headers, _ = await _sign_in(client, db_session, role=AdminRole.super_admin)
    body = {
        "title": "Intern",
        "company": "Acme",
        "location": "Remote",
        "apply_url": f"https://example.com/apply/{uuid4().hex}",
        "description_text": "d",
    }
    first = await client.post("/admin/jobs", headers=headers, json=body)
    assert first.status_code in (200, 201), first.text

    # The duplicate pre-check misses, as it does when two creates overlap.
    real_execute = db_session.execute
    missed = {"n": 0}

    class _Empty:
        def scalar_one_or_none(self) -> None:
            return None

    async def execute(statement, *args, **kwargs):
        if missed["n"] == 0 and "jobs.fingerprint =" in str(statement):
            missed["n"] += 1
            return _Empty()
        return await real_execute(statement, *args, **kwargs)

    monkeypatch.setattr(db_session, "execute", execute)
    second = await client.post("/admin/jobs", headers=headers, json=body)

    assert missed["n"] == 1
    assert second.status_code == 400, second.text
    assert "already exists" in second.json()["detail"]
    monkeypatch.undo()
    # The session is still usable afterwards.
    assert (await client.get("/admin/me", headers=headers)).status_code == 200


async def test_two_super_admins_deactivating_each_other_cannot_both_succeed(engine) -> None:
    """Real concurrent transactions: the second must see the first one's deactivation.

    Deactivation only changes users.is_deleted. With just the admins rows
    locked, the waiting transaction kept its old view of that column and both
    removals went through, leaving no active super admin.
    """
    import asyncio

    from sqlalchemy import delete, update
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.services.users.admin_roles import LastSuperAdminError, ensure_another_super_admin_remains

    sessions = async_sessionmaker(bind=engine, expire_on_commit=False)
    x_id, y_id = uuid4(), uuid4()
    async with sessions() as setup:
        setup.add_all(
            [
                User(id=x_id, email=f"x_{x_id.hex[:8]}@example.com"),
                User(id=y_id, email=f"y_{y_id.hex[:8]}@example.com"),
            ]
        )
        await setup.flush()
        setup.add_all(
            [
                Admin(id=uuid4(), user_id=x_id, role=AdminRole.super_admin),
                Admin(id=uuid4(), user_id=y_id, role=AdminRole.super_admin),
            ]
        )
        await setup.commit()

    try:
        async with sessions() as first, sessions() as second:
            # X deactivates Y: guard passes, change made, transaction still open.
            await ensure_another_super_admin_remains(first, y_id)
            await first.execute(update(User).where(User.id == y_id).values(is_deleted=True))

            # Y deactivates X at the same moment: waits on the first one's locks.
            waiting = asyncio.create_task(ensure_another_super_admin_remains(second, x_id))
            await asyncio.sleep(0.3)
            assert not waiting.done()

            await first.commit()
            with pytest.raises(LastSuperAdminError):
                await asyncio.wait_for(waiting, timeout=10)
            await second.rollback()
    finally:
        async with sessions() as cleanup:
            await cleanup.execute(delete(Admin).where(Admin.user_id.in_([x_id, y_id])))
            await cleanup.execute(delete(User).where(User.id.in_([x_id, y_id])))
            await cleanup.commit()
