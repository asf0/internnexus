"""Admin overview dashboard routes."""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import AdminDep
from app.infra.db import get_db
from app.infra.rate_limiter import RATE_LIMITS, limiter
from app.models import (
    Job,
    JobBoardSnapshot,
    JobClick,
    MCPInvocation,
    PipelineCommand,
    PipelineCommandStatus,
    PipelineRun,
    PipelineRunStatus,
    User,
)
from app.schemas.admin import (
    AdminOverviewResponse,
    OverviewBoards,
    OverviewClicks,
    OverviewDailyPoint,
    OverviewJobs,
    OverviewMCP,
    OverviewPipeline,
    OverviewUsers,
    PipelineRunResponse,
)
from app.services.maintenance import load_status

from .shared import BOARD_OVERDUE_DAYS

router = APIRouter(prefix="/overview")


@router.get("")
@limiter.limit(RATE_LIMITS["admin_read"])
async def get_overview(
    request: Request,
    _admin: AdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AdminOverviewResponse:
    now = datetime.now(timezone.utc)
    overdue = now - timedelta(days=BOARD_OVERDUE_DAYS)
    d7 = now - timedelta(days=7)
    d14 = now - timedelta(days=14)

    maintenance = await load_status(db)

    latest_run = (
        await db.execute(select(PipelineRun).order_by(PipelineRun.started_at.desc()).limit(1))
    ).scalar_one_or_none()
    last_success_at = (
        await db.execute(
            select(func.max(PipelineRun.completed_at)).where(
                PipelineRun.status == PipelineRunStatus.completed
            )
        )
    ).scalar_one_or_none()
    commands = (
        await db.execute(
            select(
                func.count(PipelineCommand.id)
                .filter(PipelineCommand.status == PipelineCommandStatus.pending)
                .label("pending"),
                func.count(PipelineCommand.id)
                .filter(PipelineCommand.status == PipelineCommandStatus.running)
                .label("running"),
            )
        )
    ).one()

    jobs = (
        await db.execute(
            select(
                func.count(Job.id).label("total"),
                func.count(Job.id).filter(Job.is_active.is_(True)).label("active"),
                func.count(func.distinct(Job.company)).filter(Job.is_active.is_(True)).label("companies"),
                func.max(Job.last_seen).filter(Job.is_active.is_(True)).label("newest_seen"),
                func.max(Job.posted_at).filter(Job.is_active.is_(True)).label("newest_posted"),
            )
        )
    ).one()

    boards = (
        await db.execute(
            select(
                func.count().label("total"),
                func.count().filter(JobBoardSnapshot.last_verified_at < overdue).label("overdue"),
                func.count().filter(JobBoardSnapshot.last_verified_at < d14).label("u14"),
            ).select_from(JobBoardSnapshot)
        )
    ).one()

    users = (
        await db.execute(
            select(
                func.count(User.id).label("total"),
                func.count(User.id).filter(User.created_at >= d7, User.created_at < now).label("new"),
                func.count(User.id).filter(User.created_at >= d14, User.created_at < d7).label("prev"),
            )
        )
    ).one()

    clicks = (
        await db.execute(
            select(
                func.count(JobClick.id).filter(JobClick.clicked_at >= d7, JobClick.clicked_at < now).label("cur"),
                func.count(JobClick.id).filter(JobClick.clicked_at >= d14, JobClick.clicked_at < d7).label("prev"),
            )
            # The WHERE lets Postgres use the clicked_at index instead of
            # scanning every click; the FILTERs then split the 14 days.
            .where(JobClick.clicked_at >= d14, JobClick.clicked_at < now)
        )
    ).one()

    mcp = (
        await db.execute(
            select(
                func.count(MCPInvocation.id)
                .filter(MCPInvocation.invoked_at >= d7, MCPInvocation.invoked_at < now)
                .label("cur"),
                func.count(MCPInvocation.id)
                .filter(MCPInvocation.invoked_at >= d7, MCPInvocation.invoked_at < now, MCPInvocation.success.is_(True))
                .label("ok"),
                func.count(MCPInvocation.id)
                .filter(MCPInvocation.invoked_at >= d14, MCPInvocation.invoked_at < d7)
                .label("prev"),
            )
            .where(MCPInvocation.invoked_at >= d14, MCPInvocation.invoked_at < now)
        )
    ).one()
    calls_7d = int(mcp.cur or 0)

    return AdminOverviewResponse(
        generated_at=now,
        maintenance_enabled=maintenance.enabled,
        pipeline=OverviewPipeline(
            latest_run=PipelineRunResponse(
                id=latest_run.id,
                status=latest_run.status.value,
                step_completed=latest_run.step_completed,
                error_message=latest_run.error_message,
                error_step=latest_run.error_step,
                started_at=latest_run.started_at,
                completed_at=latest_run.completed_at,
                results=latest_run.results,
            )
            if latest_run
            else None,
            last_success_at=last_success_at,
            pending_commands=int(commands.pending or 0),
            running_commands=int(commands.running or 0),
        ),
        jobs=OverviewJobs(
            total=int(jobs.total or 0),
            active=int(jobs.active or 0),
            companies=int(jobs.companies or 0),
            newest_seen_at=jobs.newest_seen,
            newest_posted_at=jobs.newest_posted,
        ),
        boards=OverviewBoards(
            total=int(boards.total or 0),
            unverified_11d=int(boards.overdue or 0),
            unverified_14d=int(boards.u14 or 0),
        ),
        users=OverviewUsers(
            total=int(users.total or 0), new_7d=int(users.new or 0), new_prev_7d=int(users.prev or 0)
        ),
        clicks=OverviewClicks(last_7d=int(clicks.cur or 0), prev_7d=int(clicks.prev or 0)),
        mcp=OverviewMCP(
            calls_7d=calls_7d,
            calls_prev_7d=int(mcp.prev or 0),
            success_rate_7d=round(int(mcp.ok or 0) / calls_7d * 100, 2) if calls_7d else None,
        ),
    )


async def _daily_counts(db: AsyncSession, column, since: datetime, until: datetime) -> dict[str, int]:
    day = func.date(func.timezone("UTC", column))
    rows = (
        await db.execute(
            select(day.label("day"), func.count().label("n"))
            .where(column >= since, column < until)
            .group_by(day)
        )
    ).all()
    return {row.day.isoformat(): int(row.n) for row in rows}


@router.get("/daily")
@limiter.limit(RATE_LIMITS["admin_read"])
async def get_overview_daily(
    request: Request,
    _admin: AdminDep,
    db: Annotated[AsyncSession, Depends(get_db)],
    days: Annotated[int, Query(ge=1, le=90)] = 30,
) -> list[OverviewDailyPoint]:
    today = datetime.now(timezone.utc).date()
    first = today - timedelta(days=days - 1)
    since = datetime.combine(first, time.min, tzinfo=timezone.utc)
    until = datetime.combine(today + timedelta(days=1), time.min, tzinfo=timezone.utc)

    clicks = await _daily_counts(db, JobClick.clicked_at, since, until)
    signups = await _daily_counts(db, User.created_at, since, until)
    calls = await _daily_counts(db, MCPInvocation.invoked_at, since, until)

    points = []
    for offset in range(days):
        key = (first + timedelta(days=offset)).isoformat()
        points.append(
            OverviewDailyPoint(
                date=key,
                clicks=clicks.get(key, 0),
                signups=signups.get(key, 0),
                mcp_calls=calls.get(key, 0),
            )
        )
    return points
