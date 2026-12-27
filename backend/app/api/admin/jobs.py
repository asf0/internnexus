"""Admin job management routes."""

from __future__ import annotations

import enum
import math
from collections.abc import Sequence
from typing import Annotated

from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from internnexus_core.identity import fingerprint_for
from internnexus_core.text import (
    clean_job_description,
    embedding_input_hash,
    job_embedding_text,
    strip_control_chars,
)
from sqlalchemy import ColumnElement, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.admin import (
    AdminJobBulkRequest,
    AdminJobCreateRequest,
    AdminJobResponse,
    AdminJobUpdateRequest,
    AdminListResponse,
)
from app.schemas.mappers import job_to_admin_response
from app.auth.dependencies import AdminDep, SuperAdminDep
from app.infra.db import SessionFactory, get_db, get_session_factory
from app.models import Job, JobClick, JobSource, JobType, WorkMode
from app.infra.rate_limiter import RATE_LIMITS, limiter
from app.services.jobs.cache_invalidation import invalidate_job_detail_cache
from app.services.jobs.catalog_counts import get_catalog_counts

from .shared import _add_admin_audit_log
from app.infra.commit import commit_or_500

router = APIRouter()
_DUPLICATE_JOB_DETAIL = "Job with this title, company, and URL already exists"
_JOB_NOT_FOUND = "Job not found"
# Up to here a page of the default order is read through the date index. Each job
# skipped costs a random read, so further in, reading and sorting them all is faster.
_MAX_INDEXED_OFFSET = 10_000
_JOB_SORT_FIELDS = {"posted_at", "title", "company", "click_count", "last_seen"}


def _parse_enum[E: enum.Enum](enum_cls: type[E], value: str | None, name: str) -> E | None:
    """Parse an optional enum query value or raise the admin 400."""
    if not value:
        return None
    try:
        return enum_cls(value)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid {name}. Must be one of: {[member.value for member in enum_cls]}",
        )


def _set_active(job: Job, is_active: bool) -> None:
    """Activate or take down a job on an admin's behalf.

    ``admin_hidden_at`` is what stops the pipeline from reactivating a taken-down
    job that is still listed upstream.
    """
    job.is_active = is_active
    if is_active:
        job.admin_hidden_at = None
    elif job.admin_hidden_at is None:
        job.admin_hidden_at = datetime.now(timezone.utc)


async def _get_job_or_404(db: AsyncSession, job_id: UUID) -> Job:
    """Fetch a job by id or raise the admin 404."""
    job = (await db.execute(select(Job).where(Job.id == job_id))).scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=404, detail=_JOB_NOT_FOUND)
    return job


async def _newest_jobs(
    db: AsyncSession, filters: Sequence[ColumnElement[bool]], *, offset: int, limit: int
) -> list[Job]:
    """One page by ``posted_at DESC NULLS LAST, id DESC``, read in the order of ``idx_jobs_posted_at``.

    Read backwards, that index starts with the undated jobs, so it cannot serve
    the order as such. It can serve the dated jobs alone; the undated ones follow.
    """
    dated = [*filters, Job.posted_at.is_not(None)]
    newest = select(Job).where(*dated).order_by(Job.posted_at.desc(), Job.id.desc())
    jobs = list((await db.execute(newest.offset(offset).limit(limit))).scalars())
    if len(jobs) == limit:
        return jobs
    if not jobs:
        # Not below zero: a dated job may have been added since the query above.
        offset = max(0, offset - (await db.execute(select(func.count()).select_from(Job).where(*dated))).scalar_one())
    undated = select(Job).where(*filters, Job.posted_at.is_(None)).order_by(Job.id.desc())
    rest = await db.execute(undated.offset(0 if jobs else offset).limit(limit - len(jobs)))
    return [*jobs, *rest.scalars()]


async def _sorted_jobs(
    db: AsyncSession, filters: Sequence[ColumnElement[bool]], sort_by: str, sort_order: str, *, offset: int, limit: int
) -> list[Job]:
    query = select(Job).where(*filters)
    if sort_by == "click_count":
        # The one order that needs the clicks of every job.
        clicks = select(JobClick.job_id, func.count().label("click_count")).group_by(JobClick.job_id).subquery()
        query = query.outerjoin(clicks, Job.id == clicks.c.job_id)
        sort_column = func.coalesce(clicks.c.click_count, 0)
    else:
        sort_column = {
            "posted_at": Job.posted_at,
            "title": func.lower(Job.title),
            "company": func.lower(Job.company),
            "last_seen": Job.last_seen,
        }[sort_by]
    direction = sort_column.asc() if sort_order == "asc" else sort_column.desc()
    if sort_by == "posted_at":
        direction = direction.nulls_last()
    query = query.order_by(direction, Job.id.asc() if sort_order == "asc" else Job.id.desc())
    return list((await db.execute(query.offset(offset).limit(limit))).scalars())


async def _count_clicks(db: AsyncSession, job_ids: list[UUID]) -> dict[UUID, int]:
    if not job_ids:
        return {}
    clicks = select(JobClick.job_id, func.count()).where(JobClick.job_id.in_(job_ids)).group_by(JobClick.job_id)
    return {row[0]: row[1] for row in (await db.execute(clicks)).all()}


@router.get("/jobs")
@limiter.limit(RATE_LIMITS["admin_read"])
async def list_jobs(
    request: Request,
    admin: AdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
    page: Annotated[int, Query(ge=1, le=1_000_000, description='Page number')] = 1,
    page_size: Annotated[int, Query(ge=1, le=100, description='Items per page')] = 20,
    search: Annotated[str | None, Query(description='Search in title and company')] = None,
    company: Annotated[str | None, Query(description='Filter by company name')] = None,
    category: Annotated[str | None, Query(description='Filter by job category')] = None,
    is_active: Annotated[bool | None, Query(description='Filter by active status')] = None,
    source: Annotated[str | None, Query(description='Filter by job source')] = None,
    job_type: Annotated[str | None, Query(description='Filter by job type')] = None,
    work_mode: Annotated[str | None, Query(description='Filter by work mode')] = None,
    sort_by: Annotated[str, Query(description='posted_at, title, company, click_count or last_seen')] = "posted_at",
    sort_order: Annotated[str, Query(description='asc or desc')] = "desc",
) -> AdminListResponse[AdminJobResponse]:
    """List all jobs with pagination and filters for admin dashboard.

    Includes click count for each job.

    Args:
        request: FastAPI request object for rate limiting
        admin: Authenticated admin user
        db: Database session
        page: Page number (1-indexed)
        page_size: Number of items per page
        search: Optional search term for title and company (case-insensitive)
        company: Optional filter by company name
        category: Optional filter by job category
        is_active: Optional filter by active status

    Returns:
        Paginated list of jobs with click counts
    """
    if sort_by not in _JOB_SORT_FIELDS:
        raise HTTPException(
            status_code=400, detail=f"Invalid sort_by. Must be one of: {sorted(_JOB_SORT_FIELDS)}"
        )
    if sort_order not in ("asc", "desc"):
        raise HTTPException(status_code=400, detail="Invalid sort_order. Must be one of: asc, desc")
    source_enum = _parse_enum(JobSource, source, "source")
    job_type_enum = _parse_enum(JobType, job_type, "job_type")
    work_mode_enum = _parse_enum(WorkMode, work_mode, "work_mode")

    filters = []
    if search:
        search_pattern = f"%{search.lower()}%"
        filters.append(
            (func.lower(Job.title).ilike(search_pattern)) | (func.lower(Job.company).ilike(search_pattern))
        )
    if company:
        filters.append(func.lower(Job.company) == company.lower())
    if category:
        filters.append(Job.job_category == category)
    if is_active is not None:
        # IS, not =: the partial indexes on active jobs say "is_active IS TRUE".
        filters.append(Job.is_active.is_(is_active))
    if source_enum is not None:
        filters.append(Job.source == source_enum)
    if job_type_enum is not None:
        filters.append(Job.job_type == job_type_enum)
    if work_mode_enum is not None:
        filters.append(Job.work_mode == work_mode_enum)

    total = (await db.execute(select(func.count()).select_from(Job).where(*filters))).scalar_one()
    offset = (page - 1) * page_size
    # Not with a text filter: walking the jobs by date is slow if few of them match,
    # and PostgreSQL cannot estimate how many will.
    newest_first = sort_by == "posted_at" and sort_order == "desc"
    if newest_first and offset <= _MAX_INDEXED_OFFSET and not (search or company):
        jobs = await _newest_jobs(db, filters, offset=offset, limit=page_size)
    else:
        jobs = await _sorted_jobs(db, filters, sort_by, sort_order, offset=offset, limit=page_size)

    clicks = await _count_clicks(db, [job.id for job in jobs])
    return AdminListResponse(
        items=[job_to_admin_response(job, click_count=clicks.get(job.id, 0)) for job in jobs],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=max(1, math.ceil(total / page_size)),
    )


@router.get("/jobs/stats")
@limiter.limit(RATE_LIMITS["admin_read"])
async def get_job_stats(
    request: Request,
    admin: AdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
    session_factory: Annotated[SessionFactory, Depends(get_session_factory)],
) -> dict:
    """Get job statistics for admin dashboard, possibly a little old (see ``catalog_counts``).

    Args:
        request: FastAPI request object for rate limiting
        admin: Authenticated admin user
        db: Database session
        session_factory: Opens the session the counts run in

    Returns:
        Dictionary with job statistics including totals and breakdown by category
    """
    # Hand back the connection the sign-in check used: counting may take a while.
    await db.rollback()
    counts = await get_catalog_counts(session_factory)
    return {
        "total_jobs": counts.total,
        "active_jobs": counts.active,
        "total_companies": counts.companies,
        "jobs_by_category": counts.by_category,
    }


@router.get("/jobs/{job_id}", responses={404: {"description": "Not found"}})
@limiter.limit(RATE_LIMITS["admin_read"])
async def get_job(
    request: Request,
    job_id: UUID,
    admin: AdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AdminJobResponse:
    """Get a single job by ID with click count.

    Args:
        request: FastAPI request object for rate limiting
        job_id: UUID of the job to retrieve
        admin: Authenticated admin user
        db: Database session

    Returns:
        Job details with click count

    Raises:
        HTTPException: 404 if job not found
    """
    # Query job with click count
    click_count_subquery = (
        select(JobClick.job_id, func.count(JobClick.id).label("click_count"))
        .where(JobClick.job_id == job_id)
        .group_by(JobClick.job_id)
        .subquery()
    )

    query = (
        select(
            Job,
            func.coalesce(click_count_subquery.c.click_count, 0).label("click_count"),
        )
        .outerjoin(click_count_subquery, Job.id == click_count_subquery.c.job_id)
        .where(Job.id == job_id)
    )

    result = await db.execute(query)
    row = result.first()

    if row is None:
        raise HTTPException(status_code=404, detail=_JOB_NOT_FOUND)

    job = row[0]
    click_count = row[1]

    return job_to_admin_response(job, click_count=int(click_count or 0))


@router.patch("/jobs/{job_id}", responses={404: {"description": "Not found"}})
@limiter.limit(RATE_LIMITS["admin_write"])
async def update_job(
    request: Request,
    job_id: UUID,
    update_data: AdminJobUpdateRequest,
    admin: AdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AdminJobResponse:
    """Update a job's details.

    Only updates fields that are provided (not None).

    Args:
        request: FastAPI request object for rate limiting
        job_id: UUID of the job to update
        update_data: Fields to update
        admin: Authenticated admin user
        db: Database session

    Returns:
        Updated job details with click count

    Raises:
        HTTPException: 404 if job not found
    """
    # Fetch the job
    job = await _get_job_or_404(db, job_id)

    # Update only provided fields
    update_fields = update_data.model_dump(exclude_unset=True)
    for text_field in ("title", "company", "location", "job_category"):
        if text_field in update_fields and isinstance(update_fields[text_field], str):
            cleaned = strip_control_chars(update_fields[text_field]) or ""
            if text_field in ("title", "company") and not cleaned:
                raise HTTPException(
                    status_code=400,
                    detail=f"{text_field} must not be empty after removing control characters",
                )
            update_fields[text_field] = cleaned

    old_title = job.title
    old_location = job.location

    for field, value in update_fields.items():
        if field != "is_active":
            setattr(job, field, value)
        elif value != job.is_active:
            # Only an actual change: saving a form that echoes "inactive" for a
            # job the pipeline retired is not an admin take-down.
            _set_active(job, value)

    if job.location != old_location:
        job.city = None
        job.state = None
        job.country = None

    if job.title != old_title:
        new_hash = embedding_input_hash(job_embedding_text(job.title, job.description_text))
        if job.embedding_input_hash != new_hash:
            job.description_embedding = None
            job.embedding_input_hash = new_hash
            if job.embedding_skip_reason == "embedding_permanent_error":
                job.embedding_skip_reason = None
                job.embedding_skipped_at = None
        if "job_category" not in update_fields:
            job.job_category = None
            job.classification_failures = 0

    await _add_admin_audit_log(
        db,
        actor_user_id=admin.user_id,
        action="job.update",
        target_type="job",
        target_id=job_id,
        metadata={"fields": sorted(update_fields)},
    )
    await commit_or_500(db, operation="update job", detail="Database operation failed")
    await invalidate_job_detail_cache([job_id])
    await db.refresh(job)

    # Get click count
    click_result = await db.execute(select(func.count(JobClick.id)).where(JobClick.job_id == job_id))
    click_count = click_result.scalar() or 0

    return job_to_admin_response(job, click_count=int(click_count or 0))


@router.delete("/jobs/{job_id}", responses={404: {"description": "Not found"}})
@limiter.limit(RATE_LIMITS["admin_write"])
async def delete_job(
    request: Request,
    job_id: UUID,
    admin: AdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, str]:
    """Soft delete a job by setting is_active to False.

    Args:
        request: FastAPI request object for rate limiting
        job_id: UUID of the job to deactivate
        admin: Authenticated admin user
        db: Database session

    Returns:
        Success message

    Raises:
        HTTPException: 404 if job not found
    """
    # Fetch the job
    job = await _get_job_or_404(db, job_id)

    # Soft delete
    _set_active(job, False)
    await _add_admin_audit_log(
        db,
        actor_user_id=admin.user_id,
        action="job.deactivate",
        target_type="job",
        target_id=job_id,
    )
    await commit_or_500(db, operation="deactivate job", detail="Database operation failed")
    await invalidate_job_detail_cache([job_id])

    return {"message": "Job deactivated"}


@router.post("/jobs", status_code=201, responses={400: {"description": "Bad request"}})
@limiter.limit(RATE_LIMITS["admin_write"])
async def create_job(
    request: Request,
    data: AdminJobCreateRequest,
    admin: AdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AdminJobResponse:
    """Create a new job manually via admin interface.

    Generates a unique fingerprint from title+company+apply_url and sets
    source to 'manual'.

    Args:
        request: FastAPI request object for rate limiting
        data: Job creation request with required fields
        admin: Authenticated admin user
        db: Database session

    Returns:
        Created job details

    Raises:
        HTTPException: 400 if fingerprint already exists (duplicate job)
    """
    title = strip_control_chars(data.title) or ""
    company = strip_control_chars(data.company) or ""
    location = strip_control_chars(data.location) or ""
    apply_url = strip_control_chars(data.apply_url) or ""
    description_text = clean_job_description(data.description_text) or ""
    job_category = strip_control_chars(data.job_category)

    for field_name, cleaned_value in (
        ("title", title),
        ("company", company),
        ("location", location),
        ("apply_url", apply_url),
        ("description_text", description_text),
    ):
        if not cleaned_value:
            raise HTTPException(
                status_code=400,
                detail=f"{field_name} must not be empty after removing control characters",
            )

    # Generate fingerprint using shared scheme (same as pipeline)
    fingerprint = fingerprint_for(apply_url)

    # Check for duplicate fingerprint
    existing_result = await db.execute(select(Job).where(Job.fingerprint == fingerprint))
    existing_job = existing_result.scalar_one_or_none()

    if existing_job:
        raise HTTPException(status_code=400, detail=_DUPLICATE_JOB_DETAIL)

    # Parse optional enum fields
    job_type = None
    if data.job_type:
        try:
            job_type = JobType(data.job_type)
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid job_type. Must be one of: {[t.value for t in JobType]}",
            )

    work_mode = None
    if data.work_mode:
        try:
            work_mode = WorkMode(data.work_mode)
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid work_mode. Must be one of: {[w.value for w in WorkMode]}",
            )

    # Create job
    new_job = Job(
        fingerprint=fingerprint,
        source=JobSource.manual,
        title=title,
        company=company,
        location=location,
        apply_url=apply_url,
        description_text=description_text,
        embedding_input_hash=embedding_input_hash(job_embedding_text(title, description_text)),
        job_category=job_category,
        job_type=job_type,
        work_mode=work_mode,
        posted_at=data.posted_at or datetime.now(timezone.utc),
        is_active=True,
    )
    db.add(new_job)
    try:
        await db.flush()
    except IntegrityError as exc:
        # A concurrent create (or a pipeline insert) took the fingerprint
        # between the check above and this insert.
        await db.rollback()
        raise HTTPException(status_code=400, detail=_DUPLICATE_JOB_DETAIL) from exc
    new_job_id = new_job.id
    await _add_admin_audit_log(
        db,
        actor_user_id=admin.user_id,
        action="job.create",
        target_type="job",
        target_id=new_job_id,
        metadata={"source": JobSource.manual.value},
    )
    await commit_or_500(db, operation="create job", detail="Database operation failed")
    await invalidate_job_detail_cache([new_job_id])
    await db.refresh(new_job)

    return job_to_admin_response(new_job, click_count=0)


@router.delete("/jobs/{job_id}/hard", responses={400: {"description": "Bad request"}, 404: {"description": "Not found"}})
@limiter.limit(RATE_LIMITS["admin_destructive"])
async def hard_delete_job(
    request: Request,
    job_id: UUID,
    super_admin: SuperAdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, str]:
    """Permanently delete a job from the database.

    Only allows hard delete if job is already soft-deleted (is_active = False).
    Only super admins can hard delete jobs.

    This also deletes the record that an admin took the job down
    (``admin_hidden_at``): if the posting is still listed upstream and changes,
    the pipeline adds it again as a new, active job. To keep a job off the site,
    leave it deactivated.

    Args:
        request: FastAPI request object for rate limiting
        job_id: UUID of the job to permanently delete
        super_admin: Authenticated super admin user
        db: Database session

    Returns:
        Success message

    Raises:
        HTTPException: 404 if job not found, 400 if job is still active
    """
    # Fetch the job
    job = await _get_job_or_404(db, job_id)

    # Check if job is soft-deleted
    if job.is_active:
        raise HTTPException(
            status_code=400,
            detail="Cannot hard delete an active job. Soft delete first.",
        )

    # Hard delete
    await _add_admin_audit_log(
        db,
        actor_user_id=super_admin.user_id,
        action="job.hard_delete",
        target_type="job",
        target_id=job_id,
        metadata={"title": job.title, "company": job.company},
    )
    await db.delete(job)
    await commit_or_500(db, operation="hard delete job", detail="Database operation failed")
    await invalidate_job_detail_cache([job_id])

    return {"message": "Job permanently deleted"}


@router.post("/jobs/bulk", responses={400: {"description": "Bad request"}})
@limiter.limit(RATE_LIMITS["admin_bulk"])
async def bulk_job_action(
    request: Request,
    data: AdminJobBulkRequest,
    super_admin: SuperAdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, int | str]:
    """Perform bulk actions on multiple jobs.

    Supported actions: activate, deactivate, delete (soft delete).
    Only super admins can perform bulk actions.

    Args:
        request: FastAPI request object for rate limiting
        data: Bulk action request with job_ids and action
        super_admin: Authenticated super admin user
        db: Database session

    Returns:
        Count of affected jobs

    Raises:
        HTTPException: 400 if invalid action
    """
    # Validate action
    valid_actions = ["activate", "deactivate", "delete"]
    if data.action not in valid_actions:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid action. Must be one of: {valid_actions}",
        )

    # Determine new is_active value
    new_is_active = data.action == "activate"

    # Update jobs
    result = await db.execute(select(Job).where(Job.id.in_(data.job_ids)))
    jobs = result.scalars().all()

    affected_ids = [job.id for job in jobs]  # read before commit expires the instances
    for job in jobs:
        _set_active(job, new_is_active)

    await _add_admin_audit_log(
        db,
        actor_user_id=super_admin.user_id,
        action=f"job.bulk_{data.action}",
        target_type="job",
        metadata={"job_ids": [str(job_id) for job_id in data.job_ids], "affected_count": len(jobs)},
    )
    await commit_or_500(db, operation="bulk job action", detail="Database operation failed")
    await invalidate_job_detail_cache(affected_ids)

    return {"affected_count": len(jobs), "action": data.action}
