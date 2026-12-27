"""Admin job-board snapshot routes."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from internnexus_core.jobs import DEFAULT_BOARD_OVERDUE_DAYS, DEFAULT_BOARD_STALE_DAYS
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import AdminDep
from app.infra.db import get_db
from app.infra.rate_limiter import RATE_LIMITS, limiter
from app.models import Job, JobBoardSnapshot, JobSource
from app.schemas.admin import AdminListResponse, BoardResponse, BoardSourceStats, BoardStatsResponse

from .shared import paginate, parse_enum, validate_sort

router = APIRouter(prefix="/boards")

_SORT_COLUMNS = {
    "last_verified_at": JobBoardSnapshot.last_verified_at,
    "job_count": JobBoardSnapshot.job_count,
    "company_slug": JobBoardSnapshot.company_slug,
    "changed_at": JobBoardSnapshot.changed_at,
}


@router.get("/stats")
@limiter.limit(RATE_LIMITS["admin_read"])
async def get_board_stats(
    request: Request,
    _admin: AdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> BoardStatsResponse:
    now = datetime.now(timezone.utc)
    overdue = now - timedelta(days=DEFAULT_BOARD_OVERDUE_DAYS)
    d14 = now - timedelta(days=DEFAULT_BOARD_STALE_DAYS)

    board_rows = (
        await db.execute(
            select(
                JobBoardSnapshot.source,
                func.count().label("boards"),
                func.coalesce(func.sum(JobBoardSnapshot.job_count), 0).label("jobs_listed"),
                func.count().filter(JobBoardSnapshot.last_verified_at < overdue).label("overdue"),
                func.count().filter(JobBoardSnapshot.last_verified_at < d14).label("u14"),
                func.max(JobBoardSnapshot.last_verified_at).label("last_verified"),
            ).group_by(JobBoardSnapshot.source)
        )
    ).all()
    job_rows = (
        await db.execute(
            select(Job.source, func.count(Job.id).label("active"))
            .where(Job.is_active.is_(True))
            .group_by(Job.source)
        )
    ).all()

    active_by_source = {row.source: int(row.active) for row in job_rows}
    stats: dict[JobSource, BoardSourceStats] = {}
    for row in board_rows:
        stats[row.source] = BoardSourceStats(
            source=row.source.value,
            boards=int(row.boards),
            jobs_listed=int(row.jobs_listed or 0),
            active_jobs=active_by_source.get(row.source, 0),
            unverified_11d=int(row.overdue or 0),
            unverified_14d=int(row.u14 or 0),
            last_verified_at=row.last_verified,
        )
    for source, active in active_by_source.items():
        if source not in stats:
            stats[source] = BoardSourceStats(
                source=source.value,
                boards=0,
                jobs_listed=0,
                active_jobs=active,
                unverified_11d=0,
                unverified_14d=0,
                last_verified_at=None,
            )

    sources = sorted(stats.values(), key=lambda s: (-s.active_jobs, s.source))
    return BoardStatsResponse(total_boards=sum(s.boards for s in sources), sources=sources)


@router.get("", responses={400: {"description": "Bad request"}})
@limiter.limit(RATE_LIMITS["admin_read"])
async def list_boards(
    request: Request,
    _admin: AdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
    source: str | None = None,
    search: str | None = None,
    min_days_unverified: Annotated[int | None, Query(ge=0, le=3650)] = None,
    sort_by: str = "last_verified_at",
    sort_order: Literal["asc", "desc"] = "asc",
) -> AdminListResponse[BoardResponse]:
    now = datetime.now(timezone.utc)
    validate_sort(sort_by, sort_order, _SORT_COLUMNS)
    sort_column = _SORT_COLUMNS[sort_by]

    query = select(
        JobBoardSnapshot.source,
        JobBoardSnapshot.company_slug,
        JobBoardSnapshot.job_count,
        JobBoardSnapshot.last_verified_at,
        JobBoardSnapshot.changed_at,
    )
    source_enum = parse_enum(JobSource, source, "source")
    if source_enum is not None:
        query = query.where(JobBoardSnapshot.source == source_enum)
    if search:
        query = query.where(JobBoardSnapshot.company_slug.ilike(f"%{search}%"))
    if min_days_unverified is not None:
        query = query.where(
            JobBoardSnapshot.last_verified_at <= now - timedelta(days=min_days_unverified)
        )

    direction = sort_column.asc() if sort_order == "asc" else sort_column.desc()

    def _map(row) -> BoardResponse:
        return BoardResponse(
            source=row.source.value,
            company_slug=row.company_slug,
            job_count=row.job_count,
            last_verified_at=row.last_verified_at,
            changed_at=row.changed_at,
            days_since_verified=round((now - row.last_verified_at).total_seconds() / 86400, 4),
        )

    return await paginate(
        db,
        base_query=query,
        page=page,
        page_size=page_size,
        mapper=_map,
        order_by=(direction, JobBoardSnapshot.source.asc(), JobBoardSnapshot.company_slug.asc()),
    )
