"""Admin MCP API key management routes."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import AdminDep
from app.infra.commit import commit_or_500
from app.infra.db import get_db
from app.infra.rate_limiter import RATE_LIMITS, limiter
from app.models import MCPApiKey, MCPInvocation, User
from app.schemas.admin import AdminListResponse, AdminMCPKeyResponse

from .shared import _add_admin_audit_log, paginate

router = APIRouter(prefix="/mcp-keys")

_STATUSES = ("active", "revoked", "expired")


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _key_status(revoked_at: datetime | None, expires_at: datetime, now: datetime) -> str:
    if revoked_at is not None:
        return "revoked"
    if _aware(expires_at) <= now:
        return "expired"
    return "active"


def _to_response(
    key: MCPApiKey, user: User, calls: int, failed: int, now: datetime
) -> AdminMCPKeyResponse:
    return AdminMCPKeyResponse(
        id=key.id,
        name=key.name,
        key_prefix=key.key_prefix,
        user_id=key.user_id,
        user_email=user.email,
        user_name=user.name,
        created_at=key.created_at,
        expires_at=key.expires_at,
        last_used_at=key.last_used_at,
        revoked_at=key.revoked_at,
        status=_key_status(key.revoked_at, key.expires_at, now),
        calls_30d=calls,
        failed_30d=failed,
    )


def _usage_subquery(since: datetime):
    return (
        select(
            MCPInvocation.mcp_api_key_id.label("key_id"),
            func.count(MCPInvocation.id).label("calls"),
            func.count(MCPInvocation.id).filter(MCPInvocation.success.is_(False)).label("failed"),
        )
        .where(MCPInvocation.mcp_api_key_id.is_not(None), MCPInvocation.invoked_at >= since)
        .group_by(MCPInvocation.mcp_api_key_id)
        .subquery()
    )


@router.get("", responses={400: {"description": "Bad request"}})
@limiter.limit(RATE_LIMITS["admin_read"])
async def list_mcp_keys(
    request: Request,
    _admin: AdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    status: str | None = None,
    search: str | None = None,
) -> AdminListResponse[AdminMCPKeyResponse]:
    if status is not None and status not in _STATUSES:
        raise HTTPException(
            status_code=400, detail=f"Invalid status. Must be one of: {list(_STATUSES)}"
        )
    now = datetime.now(timezone.utc)
    usage = _usage_subquery(now - timedelta(days=30))

    conditions = []
    if status == "revoked":
        conditions.append(MCPApiKey.revoked_at.is_not(None))
    elif status == "expired":
        conditions.extend((MCPApiKey.revoked_at.is_(None), MCPApiKey.expires_at <= now))
    elif status == "active":
        conditions.extend((MCPApiKey.revoked_at.is_(None), MCPApiKey.expires_at > now))
    if search:
        pattern = f"%{search}%"
        conditions.append(
            or_(
                User.email.ilike(pattern),
                MCPApiKey.name.ilike(pattern),
                MCPApiKey.key_prefix.ilike(pattern),
            )
        )

    query = (
        select(
            MCPApiKey,
            User,
            func.coalesce(usage.c.calls, 0).label("calls"),
            func.coalesce(usage.c.failed, 0).label("failed"),
        )
        .join(User, User.id == MCPApiKey.user_id)
        .outerjoin(usage, usage.c.key_id == MCPApiKey.id)
        .where(*conditions)
    )
    count_stmt = select(func.count(MCPApiKey.id))
    if search:
        count_stmt = count_stmt.join(User, User.id == MCPApiKey.user_id)
    count_stmt = count_stmt.where(*conditions)

    return await paginate(
        db,
        base_query=query,
        page=page,
        page_size=page_size,
        mapper=lambda row: _to_response(row[0], row[1], int(row[2] or 0), int(row[3] or 0), now),
        order_by=(
            MCPApiKey.last_used_at.desc().nulls_last(),
            MCPApiKey.created_at.desc(),
            MCPApiKey.id.desc(),
        ),
        count_stmt=count_stmt,
    )


@router.post(
    "/{key_id}/revoke",
    responses={400: {"description": "Key already revoked"}, 404: {"description": "Not found"}},
)
@limiter.limit(RATE_LIMITS["admin_write"])
async def revoke_mcp_key(
    request: Request,
    key_id: UUID,
    admin: AdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AdminMCPKeyResponse:
    row = (
        await db.execute(
            select(MCPApiKey, User)
            .join(User, User.id == MCPApiKey.user_id)
            .where(MCPApiKey.id == key_id)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="MCP key not found")
    key, user = row
    if key.revoked_at is not None:
        raise HTTPException(status_code=400, detail="Key already revoked")

    now = datetime.now(timezone.utc)
    # Same effect as the user-facing MCPApiKeyService.revoke: keys are looked up
    # by hash on every request and checked for revoked_at, so there is no auth
    # cache to invalidate.
    key.revoked_at = now
    await _add_admin_audit_log(
        db,
        actor_user_id=admin.user_id,
        action="mcp_key.revoke",
        target_type="mcp_key",
        target_id=key.id,
        metadata={"user_id": str(key.user_id), "key_prefix": key.key_prefix},
    )
    await commit_or_500(db, operation="revoke mcp key", detail="Database operation failed")

    counts = (
        await db.execute(
            select(
                func.count(MCPInvocation.id),
                func.count(MCPInvocation.id).filter(MCPInvocation.success.is_(False)),
            ).where(
                MCPInvocation.mcp_api_key_id == key_id,
                MCPInvocation.invoked_at >= now - timedelta(days=30),
            )
        )
    ).one()
    await db.refresh(key)
    await db.refresh(user)
    return _to_response(key, user, int(counts[0] or 0), int(counts[1] or 0), now)
