"""Admin maintenance-mode switch."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import AdminDep
from app.infra.commit import commit_or_500
from app.infra.db import get_db
from app.infra.rate_limiter import RATE_LIMITS, limiter
from app.schemas.maintenance import MaintenanceStatus, MaintenanceUpdateRequest
from app.services.maintenance import invalidate_cache, load_status, set_maintenance

from .shared import _add_admin_audit_log

router = APIRouter()


@router.get("/maintenance")
@limiter.limit(RATE_LIMITS["admin_read"])
async def get_admin_maintenance(
    request: Request,
    admin: AdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> MaintenanceStatus:
    """Current maintenance state, read straight from the database."""
    return await load_status(db)


@router.put("/maintenance")
@limiter.limit(RATE_LIMITS["admin_write"])
async def update_admin_maintenance(
    request: Request,
    data: MaintenanceUpdateRequest,
    admin: AdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> MaintenanceStatus:
    """Turn maintenance mode on or off, or change the message. Audited."""
    previous = await load_status(db)
    if data.enabled and previous.enabled:
        action = "maintenance.update_message"
    else:
        action = "maintenance.enable" if data.enabled else "maintenance.disable"
    await set_maintenance(
        db, enabled=data.enabled, message=data.message, actor_user_id=admin.user_id
    )
    await _add_admin_audit_log(
        db,
        actor_user_id=admin.user_id,
        action=action,
        target_type="site",
        metadata={"message": data.message} if data.message else None,
    )
    await commit_or_500(db, operation="update maintenance mode")
    invalidate_cache()
    return await load_status(db)
