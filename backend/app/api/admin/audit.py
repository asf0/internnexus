"""Admin audit-log routes."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import AdminDep
from app.infra.db import get_db
from app.infra.rate_limiter import RATE_LIMITS, limiter
from app.models import AdminAuditLog
from app.schemas.admin import AdminListResponse, AuditFacetsResponse, AuditLogResponse

from .shared import paginate

router = APIRouter(prefix="/audit-logs")


@router.get("/facets")
@limiter.limit(RATE_LIMITS["admin_read"])
async def get_audit_facets(
    request: Request,
    _admin: AdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AuditFacetsResponse:
    actions = (
        await db.scalars(select(AdminAuditLog.action).distinct().order_by(AdminAuditLog.action))
    ).all()
    target_types = (
        await db.scalars(
            select(AdminAuditLog.target_type).distinct().order_by(AdminAuditLog.target_type)
        )
    ).all()
    return AuditFacetsResponse(actions=list(actions), target_types=list(target_types))


@router.get("")
@limiter.limit(RATE_LIMITS["admin_read"])
async def list_audit_logs(
    request: Request,
    _admin: AdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
    action: str | None = None,
    target_type: str | None = None,
    actor: str | None = None,
    target_id: UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> AdminListResponse[AuditLogResponse]:
    conditions = []
    if action:
        conditions.append(AdminAuditLog.action == action)
    if target_type:
        conditions.append(AdminAuditLog.target_type == target_type)
    if actor:
        conditions.append(AdminAuditLog.actor_email.ilike(f"%{actor}%"))
    if target_id:
        conditions.append(AdminAuditLog.target_id == target_id)
    if date_from:
        conditions.append(
            AdminAuditLog.created_at >= datetime.combine(date_from, time.min, tzinfo=timezone.utc)
        )
    if date_to and date_to < date.max:
        conditions.append(
            AdminAuditLog.created_at
            < datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=timezone.utc)
        )

    def _map(row: AdminAuditLog) -> AuditLogResponse:
        return AuditLogResponse(
            id=row.id,
            actor_user_id=row.actor_user_id,
            actor_email=row.actor_email,
            action=row.action,
            target_type=row.target_type,
            target_id=row.target_id,
            metadata=row.metadata_,
            created_at=row.created_at,
        )

    return await paginate(
        db,
        base_query=select(AdminAuditLog).where(*conditions),
        page=page,
        page_size=page_size,
        mapper=_map,
        order_by=(AdminAuditLog.created_at.desc(), AdminAuditLog.id.desc()),
        scalars=True,
    )
