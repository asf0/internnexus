"""Public maintenance-mode status."""

from __future__ import annotations

from fastapi import APIRouter, Request

from app.infra.rate_limiter import RATE_LIMITS, limiter
from app.schemas.maintenance import MaintenanceStatus
from app.services.maintenance import get_cached_status

router = APIRouter(tags=["maintenance"])


@router.get("/maintenance")
@limiter.limit(RATE_LIMITS["health"])
async def get_maintenance_status(request: Request) -> MaintenanceStatus:
    """Whether the site is in maintenance mode, and the message to show."""
    status = await get_cached_status()
    # updated_at is admin detail; the public only needs the flag and message.
    return MaintenanceStatus(enabled=status.enabled, message=status.message)
