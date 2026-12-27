"""Job repository for database operations."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import cast
from uuid import UUID

from sqlalchemy import String, and_, bindparam, distinct, func, or_, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, load_only
from sqlalchemy.sql.elements import ColumnElement

from app.models import Job
from app.repositories.base import BaseRepository
from app.services.jobs.posted_within import DEFAULT_JOB_POSTED_WITHIN_DAYS


class JobRepository(BaseRepository[Job]):
    """Repository for Job model operations."""

    def __init__(self, session: AsyncSession):
        super().__init__(Job, session)

    async def get_detail_by_id(self, job_id: UUID) -> Job | None:
        """Fetch only fields used by the public detail response."""
        stmt = (
            select(Job)
            .where(Job.id == job_id)
            .options(
                load_only(
                    Job.id, Job.source, Job.title, Job.company, Job.location,
                    Job.city, Job.state, Job.country, Job.apply_url,
                    Job.description_text, Job.job_category, Job.job_type,
                    Job.work_mode, Job.posted_at, Job.is_active,
                )
            )
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_related_source_by_id(self, job_id: UUID) -> Job | None:
        """Fetch only the four columns needed to resolve related jobs."""
        stmt = (
            select(Job)
            .where(Job.id == job_id)
            .options(load_only(Job.id, Job.is_active, Job.company, Job.job_category))
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    @staticmethod
    def _sitemap_filter() -> ColumnElement[bool]:
        """Rows the public job listing will actually serve.

        Must mirror JobSearchService's unfiltered listing, which is active-only
        and additionally windowed to DEFAULT_JOB_POSTED_WITHIN_DAYS (see
        app/services/jobs/search.py). Listing every active row instead would
        publish tens of thousands of URLs that the site links from nowhere.
        Note this also excludes undated jobs, since ``posted_at >= cutoff`` is
        never true for NULL.
        """
        cutoff = datetime.now(timezone.utc) - timedelta(days=DEFAULT_JOB_POSTED_WITHIN_DAYS)
        return and_(Job.is_active.is_(True), Job.posted_at >= cutoff)

    async def count_sitemap_jobs(self) -> int:
        """Count the jobs a sitemap should list. Sizes the chunk set."""
        stmt = select(func.count()).select_from(Job).where(self._sitemap_filter())
        result = await self.session.execute(stmt)
        return result.scalar_one()

    async def get_sitemap_ids(self, limit: int, offset: int) -> list[tuple[UUID, datetime]]:
        """Get (id, posted_at) for listable jobs, for sitemap generation.

        The ordering must be total: sitemap chunks page through this with
        OFFSET, so a non-deterministic tie-break would duplicate rows in one
        chunk and drop them from another. ``id`` supplies that tie-break.
        """
        stmt = (
            select(Job.id, Job.posted_at)
            .where(self._sitemap_filter())
            .order_by(Job.posted_at.desc(), Job.id)
            .limit(limit)
            .offset(offset)
        )
        result = await self.session.execute(stmt)
        return [(row[0], cast(datetime, row[1])) for row in result.all()]

    async def get_related_candidates(
        self,
        job_id: UUID,
        company: str,
        category: str | None,
        limit: int,
    ) -> list[Job]:
        """Active jobs related to one job: same company first, then same category.

        Two index-backed queries instead of one ``OR`` + ``ORDER BY``. The
        single-statement form had to materialize every active row in the
        posting window before its top-N sort could run -- at production scale
        that was 471k rows per job-detail view. Each statement here matches a
        ``(company|job_category, posted_at DESC, id) WHERE is_active`` index
        and can stop after ``limit`` rows.

        Semantics are unchanged: company matches outrank category matches,
        recency and ``id`` break ties, and a job that matches both is returned
        once.
        """
        options = load_only(
            Job.id, Job.source, Job.title, Job.company, Job.location,
            Job.city, Job.state, Job.country, Job.apply_url,
            Job.job_category, Job.job_type, Job.work_mode, Job.posted_at,
            Job.is_active,
        )
        base = (
            select(Job)
            .where(self._sitemap_filter(), Job.id != job_id)
            .options(options)
        )

        rows = list(
            (
                await self.session.execute(
                    base.where(Job.company == company)
                    .order_by(Job.posted_at.desc(), Job.id)
                    .limit(limit)
                )
            ).scalars().all()
        )
        if len(rows) >= limit or category is None:
            return rows

        remaining = limit - len(rows)
        stmt = base.where(Job.job_category == category, Job.company != company)
        if rows:
            stmt = stmt.where(Job.id.notin_([job.id for job in rows]))
        category_rows = (
            await self.session.execute(
                stmt.order_by(Job.posted_at.desc(), Job.id).limit(remaining)
            )
        ).scalars().all()
        rows.extend(category_rows)
        return rows

    async def find_known_places(self, names: list[str], *, min_state_count: int, min_city_count: int) -> set[str]:
        """Which of ``names`` are a country, or a state or city that enough jobs have.

        One ordered probe of each column's btree per name, whatever the size of
        the table. ``>= name ORDER BY`` rather than ``= name LIMIT 1``: with an
        equality the planner may pick a sequential scan, expecting to stop at an
        early match, and then read everything when there is none.
        """
        if not names:
            return set()
        name = func.unnest(bindparam("names", names, type_=ARRAY(String))).column_valued("name")

        def has_rows(column: InstrumentedAttribute[str | None], count: int) -> ColumnElement[bool]:
            nth = select(column).where(column >= name).order_by(column).offset(count - 1).limit(1)
            return nth.scalar_subquery() == name

        stmt = select(name).where(
            or_(has_rows(Job.country, 1), has_rows(Job.state, min_state_count), has_rows(Job.city, min_city_count))
        )
        return set((await self.session.execute(stmt)).scalars().all())

    async def count_by_category(self) -> dict[str | None, int]:
        """Jobs per category, None included. Index-only: ``idx_jobs_category``."""
        rows = await self.session.execute(select(Job.job_category, func.count()).group_by(Job.job_category))
        return {row[0]: row[1] for row in rows.all()}

    async def count_active_jobs_and_companies(self) -> tuple[int, int]:
        """Active jobs, and the companies that have one. Index-only: ``idx_jobs_company_posted_id``.

        Grouped by company first: ``count(DISTINCT company)`` sorts every job.
        """
        per_company = (
            select(Job.company, func.count().label("jobs"))
            .where(Job.is_active.is_(True))
            .group_by(Job.company)
            .subquery()
        )
        row = (
            await self.session.execute(
                select(func.coalesce(func.sum(per_company.c.jobs), 0), func.count(per_company.c.company))
            )
        ).one()
        return int(row[0]), int(row[1])

    async def count_companies(self) -> int:
        """Companies with any job. Reads the whole table: no index holds those of inactive jobs."""
        companies = select(Job.company).distinct().subquery()
        return (await self.session.execute(select(func.count(companies.c.company)))).scalar_one()

    async def newest_active_dates(self) -> tuple[datetime | None, datetime | None]:
        """The latest ``last_seen`` and ``posted_at`` of active jobs, each from the end of an index."""
        last_seen = select(func.max(Job.last_seen)).where(Job.is_active.is_(True)).scalar_subquery()
        posted_at = select(func.max(Job.posted_at)).where(Job.is_active.is_(True)).scalar_subquery()
        row = (await self.session.execute(select(last_seen, posted_at))).one()
        return row[0], row[1]

    async def get_distinct_companies(self) -> list[str]:
        """Get all distinct company names."""
        stmt = select(distinct(Job.company)).where(Job.is_active.is_(True)).order_by(Job.company)
        result = await self.session.execute(stmt)
        return [cast(str, row[0]) for row in result.all() if row[0] is not None]

    async def get_distinct_categories(self) -> list[str]:
        """Get all distinct job categories."""
        stmt = (
            select(distinct(Job.job_category))
            .where(Job.job_category.isnot(None), Job.is_active.is_(True))
            .order_by(Job.job_category)
        )
        result = await self.session.execute(stmt)
        # job_category is now a string, no enum conversion needed
        return [cast(str, row[0]) for row in result.all() if row[0]]
