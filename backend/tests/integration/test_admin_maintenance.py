"""Integration test for the admin maintenance-mode switch.

The test session runs inside a rolled-back transaction, so the flag written
here never reaches the connection the middleware reads from.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Admin, AdminAuditLog, AdminRole
from app.services.maintenance import invalidate_cache


async def _register(client, db_session: AsyncSession, *, admin: bool) -> tuple[str, UUID]:
    response = await client.post(
        "/auth/register",
        json={
            "email": f"maint_{uuid4().hex[:8]}@example.com",
            "password": "SecurePass123!",
            "name": "Maint User",
        },
    )
    assert response.status_code == 200, response.text
    user_id = UUID(response.json()["user"]["id"])
    if admin:
        db_session.add(Admin(id=uuid4(), user_id=user_id, role=AdminRole.admin))
        await db_session.commit()
    return response.json()["access_token"], user_id


@pytest.mark.integration
class TestAdminMaintenance:
    @pytest.mark.asyncio
    async def test_admin_toggles_maintenance_and_it_is_audited(self, client, db_session):
        token, user_id = await _register(client, db_session, admin=True)
        headers = {"Authorization": f"Bearer {token}"}
        try:
            enable = await client.put(
                "/admin/maintenance",
                json={"enabled": True, "message": "DB migration"},
                headers=headers,
            )
            assert enable.status_code == 200, enable.text
            assert enable.json()["enabled"] is True
            assert enable.json()["message"] == "DB migration"

            current = await client.get("/admin/maintenance", headers=headers)
            assert current.json()["enabled"] is True

            disable = await client.put(
                "/admin/maintenance", json={"enabled": False}, headers=headers
            )
            assert disable.status_code == 200
            assert disable.json()["enabled"] is False

            actions = (
                await db_session.scalars(
                    select(AdminAuditLog.action)
                    .where(AdminAuditLog.actor_user_id == user_id)
                    .order_by(AdminAuditLog.created_at)
                )
            ).all()
            assert actions == ["maintenance.enable", "maintenance.disable"]
        finally:
            invalidate_cache()

    @pytest.mark.asyncio
    async def test_non_admin_cannot_toggle(self, client, db_session):
        token, _ = await _register(client, db_session, admin=False)
        response = await client.put(
            "/admin/maintenance",
            json={"enabled": True},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 403
