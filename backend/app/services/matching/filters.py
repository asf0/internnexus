"""Post-ranking filters applied to cached match results."""

from __future__ import annotations

from collections.abc import Collection
from datetime import datetime, timedelta, timezone

from app.schemas.matching import MatchResult
from app.services.jobs.filter_values import job_types_in, parse_job_type, parse_work_mode, work_modes_in
from app.services.jobs.location_filter import filter_matches_by_location
from app.services.jobs.posted_within import DEFAULT_JOB_POSTED_WITHIN_DAYS, posted_within_cutoff
from app.services.jobs.query_parser import split_pipe_values

def parse_filter_values(filter_value: str | None) -> list[str]:
    """Parse pipe-separated filter values into a list.

    Args:
        filter_value: Raw filter value from query parameter (may contain | delimiters)

    Returns:
        List of individual filter values, empty list if no valid values
    """
    return split_pipe_values(filter_value, drop_empty=True)


def filter_matches(
    matches: list[MatchResult],
    search: str | None = None,
    company: str | None = None,
    location: str | None = None,
    category: str | None = None,
    job_type: str | None = None,
    work_mode: str | None = None,
    posted_within: str | None = None,
    known_places: Collection[str] = (),
) -> list[MatchResult]:
    """Filter match results based on provided criteria.

    Supports multiple values for filters (separated by |), using OR logic.
    For example, location="United States|Brazil" will match jobs in either location.
    ``known_places`` are the location values to compare by equality, as in ``/jobs``
    (see ``app.services.jobs.location_filter``).
    """
    filtered = matches

    if search:
        search_lower = search.lower()
        filtered = [
            m
            for m in filtered
            if (
                search_lower in m.title.lower()
                or search_lower in m.company.lower()
                # Cached match results deliberately retain only sanitized
                # description HTML, never the raw job description text.
                or search_lower in m.description_html.lower()
            )
        ]

    # Company filter with multiple values (OR logic)
    if company:
        company_values = parse_filter_values(company)
        if company_values:
            company_values_lower = [v.lower() for v in company_values]
            filtered = [m for m in filtered if any(v in m.company.lower() for v in company_values_lower)]

    # Location filter with multiple values (OR logic)
    if location:
        filtered = filter_matches_by_location(filtered, location, known_places)

    # Category filter with multiple values (OR logic)
    if category:
        category_values = parse_filter_values(category)
        if category_values:
            category_values_lower = [v.lower() for v in category_values]
            filtered = [
                m
                for m in filtered
                if m.job_category and any(v in m.job_category.lower() for v in category_values_lower)
            ]

    # Job type and work mode filters with multiple values (OR logic)
    job_types = job_types_in(job_type)
    if job_types is not None:
        filtered = [m for m in filtered if parse_job_type(m.job_type) in job_types]

    work_modes = work_modes_in(work_mode)
    if work_modes is not None:
        filtered = [m for m in filtered if parse_work_mode(m.work_mode) in work_modes]

    normalized_posted_within = posted_within.strip() if posted_within else None
    if normalized_posted_within == "all":
        pass
    elif normalized_posted_within and (
        cutoff := posted_within_cutoff(normalized_posted_within, datetime.now(timezone.utc))
    ):
        filtered = [m for m in filtered if m.posted_at and m.posted_at >= cutoff]
    else:
        filtered = apply_default_recency_filter(filtered)

    return filtered


def apply_default_recency_filter(matches: list[MatchResult]) -> list[MatchResult]:
    """Filter out matches older than DEFAULT_JOB_POSTED_WITHIN_DAYS.

    Jobs with no posted_at date are retained (recency_score defaults to 0.4 for them).
    """
    cutoff = datetime.now(timezone.utc) - timedelta(days=DEFAULT_JOB_POSTED_WITHIN_DAYS)
    return [m for m in matches if m.posted_at is None or m.posted_at >= cutoff]
