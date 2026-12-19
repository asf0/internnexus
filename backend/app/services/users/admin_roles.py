"""Guards on changes to who holds the super admin role."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Admin, AdminRole, User


class LastSuperAdminError(Exception):
    """The change would leave no active super admin."""


async def ensure_another_super_admin_remains(session: AsyncSession, user_id: UUID) -> None:
    """Raise if ``user_id`` is the only active super admin.

    Call before demoting, revoking, deactivating or deleting a super admin.
    Only super admins can grant or revoke admin roles, so losing the last one
    leaves nothing short of SQL on the server able to manage admins.

    The super admins' admin AND user rows are locked for the rest of the
    transaction: two super admins removing each other at the same moment
    would otherwise each see the other still present and both succeed. The
    user rows matter because deactivation only changes ``users.is_deleted``;
    with just the admin rows locked, a waiting transaction did not re-check
    that column and still counted the deactivated user.
    """
    rows = (
        await session.execute(
            select(Admin.user_id)
            .join(User, User.id == Admin.user_id)
            .where(Admin.role == AdminRole.super_admin, User.is_deleted.is_(False))
            .with_for_update(of=(Admin, User))
        )
    ).scalars().all()
    if user_id in rows and len(rows) <= 1:
        raise LastSuperAdminError("At least one active super admin must remain")
