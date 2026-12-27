"""Integration test for the admin maintenance-mode switch.

The test session runs inside a rolled-back transaction, so the flag written
here never reaches the connection the middleware reads from.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models import AdminAuditLog, AdminRole
from app.services.maintenance import invalidate_cache
from tests.auth_helpers import sign_in_user


@pytest.mark.integration
class TestAdminMaintenance:
    @pytest.mark.asyncio
    async def test_admin_toggles_maintenance_and_it_is_audited(self, client, db_session):
        admin = await sign_in_user(
            client, db_session, role=AdminRole.admin, email_prefix="maint", name="Maint User"
        )
        headers = admin.headers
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
                    .where(AdminAuditLog.actor_user_id == admin.user_id)
                    .order_by(AdminAuditLog.created_at)
                )
            ).all()
            assert actions == ["maintenance.enable", "maintenance.disable"]
        finally:
            invalidate_cache()

    @pytest.mark.asyncio
    async def test_non_admin_cannot_toggle(self, client, db_session):
        user = await sign_in_user(client, email_prefix="maint", name="Maint User")
        response = await client.put(
            "/admin/maintenance",
            json={"enabled": True},
            headers=user.headers,
        )
        assert response.status_code == 403
