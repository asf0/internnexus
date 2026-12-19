"""Admin user management routes."""

from __future__ import annotations

from typing import Annotated

import csv
import io
import logging
import typing
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.schemas.admin import (
    AdminListResponse,
    AdminUserResponse,
    JobClickResponse,
    UserNotesUpdateRequest,
)
from app.schemas.mappers import user_to_admin_response
from app.auth.dependencies import AdminDep, SuperAdminDep
from app.infra.db import get_db
from app.models import Admin, AdminRole, Job, JobClick, MCPApiKey, Session, User
from app.infra.rate_limiter import RATE_LIMITS, limiter

from .shared import _add_admin_audit_log, paginate, paginate_job_clicks
from app.infra.commit import commit_or_500, conflict_on_integrity_error
from app.services.users.admin_roles import LastSuperAdminError, ensure_another_super_admin_remains

logger = logging.getLogger(__name__)
router = APIRouter()
_USER_NOT_FOUND = "User not found"


def _base_user_query():
    """User select with admin/accounts eager-loaded and newest-first ordering."""
    return (
        select(User)
        .options(
            selectinload(User.admin),
            selectinload(User.accounts),
        )
        .order_by(User.created_at.desc())
    )


async def _require_another_super_admin(db: AsyncSession, user_id: UUID) -> None:
    """409 if the pending change would remove the last active super admin."""
    try:
        await ensure_another_super_admin_remains(db, user_id)
    except LastSuperAdminError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


async def _get_user_or_404(db: AsyncSession, user_id: UUID, *, stmt=None) -> User:
    """Fetch a user by id (optionally via a custom eager-load query) or 404."""
    if stmt is None:
        user = await db.get(User, user_id)
    else:
        user = (await db.execute(stmt.where(User.id == user_id))).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail=_USER_NOT_FOUND)
    return user

# ============================================================================
# User Management Endpoints
# ============================================================================


class GrantAdminRequest(BaseModel):
    """Schema for granting admin access request."""

    notes: str | None = None
    role: str = "admin"


@router.get("/users")
@limiter.limit(RATE_LIMITS["admin_read"])
async def list_users(
    request: Request,
    admin: AdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
    page: Annotated[int, Query(ge=1, le=1_000_000, description='Page number')] = 1,
    page_size: Annotated[int, Query(ge=1, le=100, description='Items per page')] = 20,
    search: Annotated[str | None, Query(description='Search in email and name')] = None,
    is_admin: Annotated[bool | None, Query(description='Filter by admin status')] = None,
    sort_by: Annotated[str, Query(description="created_at, email or name")] = "created_at",
    sort_order: Annotated[str, Query(description="asc or desc")] = "desc",
) -> AdminListResponse[AdminUserResponse]:
    """List users with pagination, search, and admin filter.

    Args:
        request: FastAPI request object for rate limiting
        admin: Authenticated admin user
        db: Database session
        page: Page number (1-indexed)
        page_size: Number of items per page
        search: Optional search term for email and name (case-insensitive)
        is_admin: Optional filter by admin status

    Returns:
        Paginated list of users with admin role and provider info
    """
    sort_columns = {
        "created_at": User.created_at,
        "email": func.lower(User.email),
        "name": func.lower(User.name),
    }
    if sort_by not in sort_columns:
        raise HTTPException(
            status_code=400, detail=f"Invalid sort_by. Must be one of: {sorted(sort_columns)}"
        )
    if sort_order not in ("asc", "desc"):
        raise HTTPException(status_code=400, detail="Invalid sort_order. Must be one of: asc, desc")
    ascending = sort_order == "asc"
    column = sort_columns[sort_by]
    primary = column.asc() if ascending else column.desc()
    if sort_by == "name":
        primary = primary.nulls_last()
    tiebreak = User.id.asc() if ascending else User.id.desc()

    # Build base query with relationships
    query = _base_user_query().order_by(None)

    # Apply search filter
    if search:
        search_pattern = f"%{search}%"
        query = query.where(
            or_(
                User.email.ilike(search_pattern),
                User.name.ilike(search_pattern),
            )
        )

    # Apply admin filter
    if is_admin is not None:
        admin_exists = select(Admin).where(Admin.user_id == User.id).exists()
        if is_admin:
            query = query.where(admin_exists)
        else:
            query = query.where(~admin_exists)

    return await paginate(
        db,
        base_query=query,
        page=page,
        page_size=page_size,
        mapper=user_to_admin_response,
        order_by=(primary, tiebreak),
        scalars=True,
    )


_FORMULA_PREFIX_CHARS = ("=", "+", "-", "@", "\t", "\r")


def _sanitize_csv_cell(value: str | None) -> str:
    """Neutralize spreadsheet formula injection in CSV cells.

    Prefixes values that could be interpreted as formulas by spreadsheet
    applications (Excel, LibreOffice Calc, Google Sheets) with a single quote.
    """
    if value is None:
        return ""
    if not isinstance(value, str):
        return str(value)
    stripped = value.lstrip()
    if stripped and stripped[0] in _FORMULA_PREFIX_CHARS:
        return "'" + value
    return value


@router.get("/users/export")
@limiter.limit(RATE_LIMITS["admin_read"])
async def export_users_csv(
    request: Request,
    admin: AdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> StreamingResponse:
    """Export all users as a CSV file.

    Args:
        request: FastAPI request object for rate limiting
        admin: Authenticated admin user
        db: Database session

    Returns:
        StreamingResponse with CSV content for download
    """
    # Query all users with admin and account relationships
    query = (
        select(User)
        .options(
            selectinload(User.admin),
            selectinload(User.accounts),
        )
        .order_by(User.created_at.desc())
    )

    result = await db.execute(query)
    users = result.scalars().all()

    # Create CSV in memory
    output = io.StringIO()
    writer = csv.DictWriter(
        output,
        fieldnames=[
            "id",
            "email",
            "name",
            "is_active",
            "admin_role",
            "provider",
            "created_at",
            "notes",
        ],
    )
    writer.writeheader()

    for user in users:
        admin_role = None
        if user.admin:
            admin_role = user.admin.role.value

        provider = None
        if user.accounts:
            provider = user.accounts[0].provider

        writer.writerow(
            {
                "id": str(user.id),
                "email": _sanitize_csv_cell(user.email),
                "name": _sanitize_csv_cell(user.name),
                "is_active": str(not user.is_deleted),
                "admin_role": _sanitize_csv_cell(admin_role),
                "provider": _sanitize_csv_cell(provider),
                "created_at": _sanitize_csv_cell(user.created_at.isoformat() if user.created_at else ""),
                "notes": _sanitize_csv_cell(user.notes),
            }
        )

    # The export holds every user's email, name and admin notes; record who
    # took it. Done after the rows are written: the commit expires the loaded
    # user objects.
    await _add_admin_audit_log(
        db,
        actor_user_id=admin.user_id,
        action="user.export",
        target_type="user",
        target_id=None,
        metadata={"rows": len(users)},
    )
    await commit_or_500(db, operation="record user export", detail="Database operation failed")

    # Reset buffer position
    output.seek(0)

    # Create streaming response
    def iter_csv() -> typing.Iterator[str]:
        yield output.getvalue()

    return StreamingResponse(
        iter_csv(),
        media_type="text/csv",
        headers={
            "Content-Disposition": f"attachment; filename=users_export_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}.csv"
        },
    )


@router.get("/users/{user_id}", responses={404: {"description": "Not found"}})
@limiter.limit(RATE_LIMITS["admin_read"])
async def get_user(
    request: Request,
    user_id: UUID,
    admin: AdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AdminUserResponse:
    """Get a single user by ID.

    Args:
        request: FastAPI request object for rate limiting
        user_id: UUID of the user to retrieve
        admin: Authenticated admin user
        db: Database session

    Returns:
        User details with admin role and provider info

    Raises:
        HTTPException: 404 if user not found
    """
    user = await _get_user_or_404(db, user_id, stmt=_base_user_query())

    return user_to_admin_response(user)


@router.post("/users/{user_id}/grant-admin", responses={400: {"description": "Bad request"}, 404: {"description": "Not found"}})
@limiter.limit(RATE_LIMITS["admin_destructive"])
async def grant_admin(
    request: Request,
    user_id: UUID,
    data: GrantAdminRequest,
    super_admin: SuperAdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, str]:
    """Grant admin access to a user. Only super admins can grant admin access.

    Args:
        request: FastAPI request object for rate limiting
        user_id: UUID of the user to grant admin access
        data: Request body with optional notes and role
        super_admin: Authenticated super admin user
        db: Database session

    Returns:
        Success message with granted role

    Raises:
        HTTPException: 404 if user not found, 400 if invalid role
    """
    # Ensure the user exists before proceeding.
    await _get_user_or_404(db, user_id)

    # Validate role
    try:
        role = AdminRole(data.role)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid role. Must be one of: {[r.value for r in AdminRole]}",
        )

    # Check if admin record already exists
    admin_result = await db.execute(select(Admin).where(Admin.user_id == user_id))
    existing_admin = admin_result.scalar_one_or_none()

    if existing_admin:
        if existing_admin.role == AdminRole.super_admin and role != AdminRole.super_admin:
            await _require_another_super_admin(db, user_id)
        # Update existing admin record
        existing_admin.role = role
        existing_admin.granted_by = super_admin.user_id
        existing_admin.granted_at = datetime.now(timezone.utc)
        if data.notes is not None:
            existing_admin.notes = data.notes
    else:
        # Create new admin record
        new_admin = Admin(
            user_id=user_id,
            role=role,
            granted_by=super_admin.user_id,
            notes=data.notes,
        )
        db.add(new_admin)

    await _add_admin_audit_log(
        db,
        actor_user_id=super_admin.user_id,
        action="admin.grant",
        target_type="user",
        target_id=user_id,
        metadata={"role": role.value},
    )
    await commit_or_500(
        db,
        operation="grant admin",
        detail="Database operation failed",
        # Two grants for the same new admin race on the unique user_id.
        error_mapper=conflict_on_integrity_error("Admin access for this user was changed concurrently. Try again."),
    )

    return {"message": "Admin access granted", "role": role.value}


@router.delete("/users/{user_id}/revoke-admin", responses={400: {"description": "Bad request"}, 404: {"description": "Not found"}})
@limiter.limit(RATE_LIMITS["admin_destructive"])
async def revoke_admin(
    request: Request,
    user_id: UUID,
    super_admin: SuperAdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, str]:
    """Revoke admin access from a user. Only super admins can revoke admin access.

    Args:
        request: FastAPI request object for rate limiting
        user_id: UUID of the user to revoke admin access
        super_admin: Authenticated super admin user
        db: Database session

    Returns:
        Success message

    Raises:
        HTTPException: 404 if user is not an admin, 400 if trying to revoke own access
    """
    # Check if admin record exists
    admin_result = await db.execute(select(Admin).where(Admin.user_id == user_id))
    admin = admin_result.scalar_one_or_none()

    if not admin:
        raise HTTPException(status_code=404, detail="User is not an admin")

    # Prevent self-revocation
    if admin.user_id == super_admin.user_id:
        raise HTTPException(status_code=400, detail="Cannot revoke your own admin access")

    if admin.role == AdminRole.super_admin:
        await _require_another_super_admin(db, user_id)

    await _add_admin_audit_log(
        db,
        actor_user_id=super_admin.user_id,
        action="admin.revoke",
        target_type="user",
        target_id=user_id,
    )
    await db.delete(admin)
    await commit_or_500(db, operation="revoke admin", detail="Database operation failed")

    return {"message": "Admin access revoked"}


@router.post("/users/{user_id}/deactivate", responses={400: {"description": "Bad request"}, 404: {"description": "Not found"}})
@limiter.limit(RATE_LIMITS["admin_destructive"])
async def deactivate_user(
    request: Request,
    user_id: UUID,
    super_admin: SuperAdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, str]:
    """Deactivate a user account. Only super admins can deactivate users.

    Args:
        request: FastAPI request object for rate limiting
        user_id: UUID of the user to deactivate
        super_admin: Authenticated super admin user
        db: Database session

    Returns:
        Success message

    Raises:
        HTTPException: 404 if user not found, 400 if trying to deactivate self
    """
    # Ensure the user exists before proceeding.
    user = await _get_user_or_404(db, user_id)

    # Prevent self-deactivation
    if user.id == super_admin.user_id:
        raise HTTPException(status_code=400, detail="Cannot deactivate your own account")

    await _require_another_super_admin(db, user_id)

    # Deactivate user
    user.is_deleted = True
    user.deleted_at = datetime.now(timezone.utc)

    # End every way in, not just new requests: without this, reactivating the
    # user later silently revived their unexpired logins and API keys.
    await db.execute(delete(Session).where(Session.user_id == user_id))
    await db.execute(
        update(MCPApiKey)
        .where(MCPApiKey.user_id == user_id, MCPApiKey.revoked_at.is_(None))
        .values(revoked_at=datetime.now(timezone.utc))
    )

    await _add_admin_audit_log(
        db,
        actor_user_id=super_admin.user_id,
        action="user.deactivate",
        target_type="user",
        target_id=user_id,
        metadata={"email": user.email},
    )
    await commit_or_500(db, operation="deactivate user", detail="Database operation failed")

    return {"message": "User deactivated"}


@router.post("/users/{user_id}/reactivate", responses={404: {"description": "Not found"}})
@limiter.limit(RATE_LIMITS["admin_write"])
async def reactivate_user(
    request: Request,
    user_id: UUID,
    super_admin: SuperAdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, str]:
    """Reactivate a user account. Only super admins can reactivate users.

    Args:
        request: FastAPI request object for rate limiting
        user_id: UUID of the user to reactivate
        super_admin: Authenticated super admin user
        db: Database session

    Returns:
        Success message

    Raises:
        HTTPException: 404 if user not found
    """
    # Ensure the user exists before proceeding.
    user = await _get_user_or_404(db, user_id)

    # Reactivate user
    user.is_deleted = False
    user.deleted_at = None

    await _add_admin_audit_log(
        db,
        actor_user_id=super_admin.user_id,
        action="user.reactivate",
        target_type="user",
        target_id=user_id,
        metadata={"email": user.email},
    )
    await commit_or_500(db, operation="reactivate user", detail="Database operation failed")

    return {"message": "User reactivated"}


@router.delete("/users/{user_id}/hard", responses={400: {"description": "Bad request"}, 404: {"description": "Not found"}})
@limiter.limit(RATE_LIMITS["admin_destructive"])
async def hard_delete_user(
    request: Request,
    user_id: UUID,
    super_admin: SuperAdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, str]:
    """Permanently delete a user from the database. Only super admins can hard delete users.

    Args:
        request: FastAPI request object for rate limiting
        user_id: UUID of the user to delete
        super_admin: Authenticated super admin user
        db: Database session

    Returns:
        Success message

    Raises:
        HTTPException: 404 if user not found, 400 if trying to delete self
    """
    # Prevent self-deletion
    if user_id == super_admin.user_id:
        raise HTTPException(status_code=400, detail="Cannot delete your own account")

    # Ensure the user exists before proceeding.
    user = await _get_user_or_404(db, user_id)
    await _require_another_super_admin(db, user_id)

    # Hard delete user. The audit row outlives the user, so it records the id
    # only: keeping the address would defeat the deletion.
    await _add_admin_audit_log(
        db,
        actor_user_id=super_admin.user_id,
        action="user.hard_delete",
        target_type="user",
        target_id=user_id,
    )
    await db.delete(user)
    await commit_or_500(db, operation="hard delete user", detail="Database operation failed")

    return {"message": "User permanently deleted"}


@router.get("/users/{user_id}/clicks", responses={404: {"description": "Not found"}})
@limiter.limit(RATE_LIMITS["admin_read"])
async def get_user_clicks(
    request: Request,
    user_id: UUID,
    admin: AdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
    page: Annotated[int, Query(ge=1, le=1_000_000, description='Page number')] = 1,
    page_size: Annotated[int, Query(ge=1, le=100, description='Items per page')] = 20,
) -> AdminListResponse[JobClickResponse]:
    """Get paginated list of job clicks for a specific user.

    Args:
        request: FastAPI request object for rate limiting
        user_id: UUID of the user to get clicks for
        admin: Authenticated admin user
        db: Database session
        page: Page number (1-indexed)
        page_size: Number of items per page

    Returns:
        Paginated list of job clicks with job title and company

    Raises:
        HTTPException: 404 if user not found
    """
    # Ensure the user exists before proceeding.
    await _get_user_or_404(db, user_id)

    # Build base query with join to get user info
    base_query = (
        select(JobClick, Job.title, Job.company, User.email, User.name)
        .join(Job, JobClick.job_id == Job.id)
        .outerjoin(User, JobClick.user_id == User.id)
        .where(JobClick.user_id == user_id)
        .order_by(JobClick.clicked_at.desc())
    )

    return await paginate_job_clicks(db, base_query, page=page, page_size=page_size)


@router.patch("/users/{user_id}/notes", responses={404: {"description": "Not found"}})
@limiter.limit(RATE_LIMITS["admin_write"])
async def update_user_notes(
    request: Request,
    user_id: UUID,
    data: UserNotesUpdateRequest,
    super_admin: SuperAdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, str]:
    """Update notes for a user. Only super admins can update user notes.

    Args:
        request: FastAPI request object for rate limiting
        user_id: UUID of the user to update notes for
        data: Request body with notes (can be null to clear)
        super_admin: Authenticated super admin user
        db: Database session

    Returns:
        Success message

    Raises:
        HTTPException: 404 if user not found
    """
    user = await _get_user_or_404(db, user_id)

    user.notes = data.notes
    await _add_admin_audit_log(
        db,
        actor_user_id=super_admin.user_id,
        action="user.notes_update",
        target_type="user",
        target_id=user_id,
    )
    await commit_or_500(db, operation="update user notes", detail="Database operation failed")

    return {"message": "User notes updated"}


@router.get("/me")
@limiter.limit(RATE_LIMITS["admin_read"])
async def get_current_admin_info(
    request: Request,
    admin: AdminDep,
) -> dict[str, str]:
    """Return current admin identity and role for the admin UI."""
    return {"id": str(admin.user_id), "role": admin.role.value}
