"""Shared helpers for admin API routers."""

from __future__ import annotations

import enum
import math
from collections.abc import Callable, Iterable
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, TypeVar
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.admin import AdminListResponse, JobClickResponse
from app.models import AdminAuditLog, JobClick, User

T = TypeVar("T")

VALID_PIPELINE_STEPS = {"ingest", "cleanup", "classify", "embed"}

# A board not verified for this long is overdue. The pipeline requests settled
# boards only every 10 days (``ingest.empty_board_refresh_days`` and
# ``ingest.source_board_refresh_days`` in pipeline/pipeline.yaml), so a healthy
# one can be that old: keep this just above the longest cadence.
BOARD_OVERDUE_DAYS = 11
# Mirrors ``sync.board_stale_days`` in pipeline/pipeline.yaml.
BOARD_STALE_DAYS = 14


def parse_enum[E: enum.Enum](enum_cls: type[E], value: str | None, name: str) -> E | None:
    """Parse an optional enum query value or raise HTTP 400."""
    if not value:
        return None
    return parse_required_enum(enum_cls, value, name)


def parse_required_enum[E: enum.Enum](enum_cls: type[E], value: str, name: str) -> E:
    """Parse a required enum string value or raise HTTP 400."""
    try:
        return enum_cls(value)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid {name}. Must be one of: {[member.value for member in enum_cls]}",
        ) from None


def validate_sort(sort_by: str, sort_order: str, allowed: Iterable[str]) -> None:
    """Validate admin sort_by and sort_order query parameters, raising HTTP 400."""
    allowed_set = set(allowed)
    if sort_by not in allowed_set:
        raise HTTPException(
            status_code=400, detail=f"Invalid sort_by. Must be one of: {sorted(allowed_set)}"
        )
    if sort_order not in ("asc", "desc"):
        raise HTTPException(status_code=400, detail="Invalid sort_order. Must be one of: asc, desc")


def utc_day_expr(column: Any) -> Any:
    """SQL expression truncating a timestamp column to its UTC calendar date."""
    return func.date(func.timezone("UTC", column))


def utc_day_window(days: int, *, now: datetime | None = None) -> tuple[date, datetime, datetime]:
    """Return ``(first_day, since_utc, until_utc)`` covering ``days`` full UTC days ending today."""
    today = (now or datetime.now(timezone.utc)).date()
    first = today - timedelta(days=days - 1)
    since = datetime.combine(first, time.min, tzinfo=timezone.utc)
    until = datetime.combine(today + timedelta(days=1), time.min, tzinfo=timezone.utc)
    return first, since, until


def dense_daily_dates(first_day: date, days: int) -> list[str]:
    """Return ISO date strings for ``days`` consecutive days starting at ``first_day``."""
    return [(first_day + timedelta(days=offset)).isoformat() for offset in range(days)]


def utc_date_bounds(column: Any, date_from: date | None, date_to: date | None) -> list[Any]:
    """Build inclusive UTC date-range SQL predicates without overflowing ``date.max``."""
    conditions: list[Any] = []
    if date_from:
        conditions.append(column >= datetime.combine(date_from, time.min, tzinfo=timezone.utc))
    if date_to and date_to < date.max:
        conditions.append(
            column < datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=timezone.utc)
        )
    return conditions


async def paginate(
    db: AsyncSession,
    *,
    base_query: Select,
    page: int,
    page_size: int,
    mapper: Callable[[Any], T],
    order_by: tuple[Any, ...] = (),
    count_stmt: Select | None = None,
    scalars: bool = False,
) -> AdminListResponse[T]:
    """Count, paginate, and map a query into an ``AdminListResponse``.

    ``base_query`` is counted before ordering, matching the previous inline
    behavior. Set ``scalars`` for entity selects (the mapper receives each ORM
    object); leave it false for joined-row selects (the mapper receives a Row).
    Pass ``count_stmt`` to preserve an efficient hand-written count.
    """
    if count_stmt is None:
        count_stmt = select(func.count()).select_from(base_query.subquery())
    total = (await db.execute(count_stmt)).scalar_one() or 0

    stmt = base_query.order_by(*order_by) if order_by else base_query
    offset = (page - 1) * page_size
    result = await db.execute(stmt.offset(offset).limit(page_size))
    rows = result.scalars().all() if scalars else result.all()

    total_pages = math.ceil(total / page_size) if total > 0 else 1
    return AdminListResponse(
        items=[mapper(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


async def paginate_job_clicks(
    db: AsyncSession,
    base_query: Select,
    page: int,
    page_size: int,
    *,
    count_stmt: Select | None = None,
    order_by: tuple[Any, ...] = (JobClick.clicked_at.desc(), JobClick.id.desc()),
) -> AdminListResponse[JobClickResponse]:
    """Count, paginate, and map a JobClick join query to an AdminListResponse.

    The query must select ``JobClick`` plus ``title``, ``company``, ``email``,
    and ``name`` columns; ``apply_url`` is included when the query selects it.
    """

    def _map(row: Any) -> JobClickResponse:
        return JobClickResponse(
            id=row.JobClick.id,
            job_id=row.JobClick.job_id,
            job_title=row.title,
            company=row.company,
            apply_url=getattr(row, "apply_url", None),
            user_id=row.JobClick.user_id,
            user_email=row.email,
            user_name=row.name,
            clicked_at=row.JobClick.clicked_at,
            utm_source=row.JobClick.utm_source,
            utm_medium=row.JobClick.utm_medium,
            utm_campaign=row.JobClick.utm_campaign,
        )

    return await paginate(
        db,
        base_query=base_query,
        page=page,
        page_size=page_size,
        mapper=_map,
        order_by=order_by,
        count_stmt=count_stmt,
    )


async def _add_admin_audit_log(
    db: AsyncSession,
    *,
    actor_user_id: UUID | None,
    action: str,
    target_type: str,
    target_id: UUID | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    actor_email = None
    if actor_user_id is not None:
        actor = await db.get(User, actor_user_id)
        actor_email = actor.email if actor else None
    db.add(
        AdminAuditLog(
            actor_user_id=actor_user_id,
            actor_email=actor_email,
            action=action,
            target_type=target_type,
            target_id=target_id,
            metadata_=metadata or {},
        )
    )
