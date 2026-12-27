"""Integration tests for related-job candidate selection.

Routing and response shape are covered without a database in
tests/unit/api/test_jobs_related.py. What needs a real database is the
ordering contract: same-company rows outrank same-category rows, ties are
deterministic, and the source/inactive/stale rows are excluded.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Job, JobSource
from app.repositories.job import JobRepository
from app.services.jobs.posted_within import DEFAULT_JOB_POSTED_WITHIN_DAYS


def _job(
    *,
    title: str,
    company: str,
    category: str | None,
    posted_at: datetime,
    is_active: bool = True,
) -> Job:
    return Job(
        id=uuid4(),
        fingerprint=f"related-{uuid4()}",
        source=JobSource.greenhouse,
        title=title,
        company=company,
        location="Remote",
        apply_url="https://example.com/apply",
        description_text="Related test job",
        job_category=category,
        posted_at=posted_at,
        is_active=is_active,
    )


@pytest.mark.integration
class TestRelatedCandidates:
    @pytest.fixture
    async def seeded(self, db_session: AsyncSession):
        now = datetime.now(timezone.utc)
        tied_company_time = now - timedelta(days=3)
        source = _job(
            title="Source",
            company="Acme",
            category="engineering",
            posted_at=now,
        )
        # Same-category rows are intentionally newer than same-company rows so
        # ordering strictly by recency would fail the priority assertion.
        # Two same-company rows share an exact posted_at to verify deterministic
        # Job.id tie-breaking, and one also matches category to verify dedup.
        tied_a = _job(title="Acme Tied A", company="Acme", category=None, posted_at=tied_company_time)
        tied_b = _job(
            title="Acme Tied B",
            company="Acme",
            category="engineering",
            posted_at=tied_company_time,
        )
        tied_ordered = sorted([tied_a, tied_b], key=lambda job: job.id)
        same_company = [
            *tied_ordered,
            _job(title="Acme Oldest", company="Acme", category=None, posted_at=now - timedelta(days=5)),
        ]
        same_category = [
            _job(title="Other Category Newer", company="Other", category="engineering", posted_at=now - timedelta(days=1)),
            _job(title="Other Category Older", company="Another", category="engineering", posted_at=now - timedelta(days=2)),
        ]
        excluded = [
            _job(title="Inactive", company="Acme", category="engineering", posted_at=now - timedelta(days=1), is_active=False),
            _job(
                title="Stale",
                company="Acme",
                category="engineering",
                posted_at=now - timedelta(days=DEFAULT_JOB_POSTED_WITHIN_DAYS + 1),
            ),
            _job(title="Unrelated", company="Nope", category="sales", posted_at=now - timedelta(days=1)),
        ]

        for job in [source, *same_company, *same_category, *excluded]:
            db_session.add(job)
        result = {
            "source": source,
            "same_company_ids": [job.id for job in same_company],
            "same_category_ids": [job.id for job in same_category],
            "excluded_ids": {job.id for job in excluded},
        }
        await db_session.commit()
        await db_session.refresh(source)
        return result

    async def test_company_matches_outrank_category_matches(
        self, db_session: AsyncSession, seeded
    ) -> None:
        """Exact ordered equality simultaneously checks company-first priority
        (even when category rows are newer), Job.id tie-breaking, deduplication
        of jobs matching both company and category, and exclusion of source,
        inactive, stale, and unrelated rows.
        """
        repo = JobRepository(db_session)
        rows = await repo.get_related_candidates(
            job_id=seeded["source"].id,
            company="Acme",
            category="engineering",
            limit=10,
        )

        assert [job.id for job in rows] == [
            *seeded["same_company_ids"],
            *seeded["same_category_ids"],
        ]

    async def test_limit_shorter_than_company_count_returns_only_company(
        self, db_session: AsyncSession, seeded
    ) -> None:
        repo = JobRepository(db_session)
        rows = await repo.get_related_candidates(
            job_id=seeded["source"].id,
            company="Acme",
            category="engineering",
            limit=2,
        )

        assert [job.id for job in rows] == seeded["same_company_ids"][:2]

    async def test_missing_category_returns_only_company_matches(
        self, db_session: AsyncSession, seeded
    ) -> None:
        repo = JobRepository(db_session)
        rows = await repo.get_related_candidates(
            job_id=seeded["source"].id,
            company="Acme",
            category=None,
            limit=10,
        )

        assert [job.id for job in rows] == seeded["same_company_ids"]
