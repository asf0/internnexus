"""Workable ATS adapter.

One request per company:
``GET https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true``
returns the account name and every published job with its HTML description.
A job open in several cities is listed once per city under the same URL;
those entries are merged into one job. Unknown accounts return 404, which the
slug cooldown handles.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, ClassVar

from pipeline.domain import JobSchema
from pipeline.stages.ingest.sources.client_base import FetchedJobs, PipelineATSClient
from pipeline.stages.ingest.sources.utils import (
    detect_job_type_from_title,
    detect_work_mode_from_text,
    join_location,
    parse_iso_datetime,
    parse_job_type,
)

logger = logging.getLogger(__name__)


def _as_utc(value: datetime | None) -> datetime | None:
    """Workable dates are plain ``YYYY-MM-DD``; pin them to UTC explicitly."""
    return value.replace(tzinfo=timezone.utc) if value is not None and value.tzinfo is None else value


class WorkableClient(PipelineATSClient):
    settings_attr: ClassVar[str] = "workable_api_url"

    def _jobs_url(self, company_slug: str) -> str:
        return f"{self.base_url}/{company_slug}"

    def _request_params(self) -> dict[str, str]:
        return {"details": "true"}

    def fetch_jobs(self, company_slug: str) -> list[JobSchema]:
        unchanged, payload, etag, body_sha256 = self._fetch_board_payload(
            company_slug,
            self._jobs_url(company_slug),
            params=self._request_params(),
        )
        if unchanged is not None:
            return unchanged
        if not isinstance(payload, dict):
            return FetchedJobs([], etag=etag, body_sha256=body_sha256) if body_sha256 is not None else []
        company = (payload.get("name") or "").strip() or company_slug
        by_url: dict[str, list[JobSchema]] = {}
        for job in payload.get("jobs") or []:
            try:
                normalized = self._normalize_job(company, job)
            except Exception as exc:  # noqa: BLE001  # one malformed posting must not fail the whole board
                logger.warning("Skipping malformed workable posting for %s: %s", company_slug, exc)
                continue
            by_url.setdefault(normalized.apply_url, []).append(normalized)
        merged = [self._merge_locations(entries) for entries in by_url.values()]
        if body_sha256 is not None:
            return FetchedJobs(merged, etag=etag, body_sha256=body_sha256)
        return merged

    @staticmethod
    def _merge_locations(entries: list[JobSchema]) -> JobSchema:
        """Collapse per-city entries of one job (same URL) into a single job."""
        if len(entries) == 1:
            return entries[0]
        # Sorted so the merged job (and the board hash) does not depend on API order.
        entries = sorted(entries, key=lambda entry: entry.location)
        locations = list(dict.fromkeys(entry.location for entry in entries if entry.location))

        def shared(field: str) -> str | None:
            values = {getattr(entry, field) for entry in entries}
            return values.pop() if len(values) == 1 else None

        return entries[0].model_copy(
            update={
                "location": "; ".join(locations),
                "city": shared("city"),
                "state": shared("state"),
                "country": shared("country"),
            }
        )

    def _normalize_job(self, company: str, job: dict[str, Any]) -> JobSchema:
        title = (job.get("title") or "").strip()
        city = job.get("city") or None
        state = job.get("state") or None
        country = job.get("country") or None
        location = join_location(city, state, country)
        return JobSchema(
            source="workable",
            title=title,
            company=company,
            location=location,
            city=city,
            state=state,
            country=country,
            apply_url=job.get("url") or job.get("shortlink") or job.get("application_url") or "",
            description_text=job.get("description") or "",
            posted_at=_as_utc(parse_iso_datetime(job.get("published_on") or job.get("created_at"))),
            job_type=parse_job_type(job.get("employment_type")) or detect_job_type_from_title(title),
            work_mode="remote" if job.get("telecommuting") is True else detect_work_mode_from_text(title, location),
        )
