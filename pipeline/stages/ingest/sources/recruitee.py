"""Recruitee ATS adapter.

One request per company: ``GET https://{slug}.recruitee.com/api/offers``
returns every published offer with its HTML description. Unknown companies
return 404, which the slug cooldown handles. A renamed company's old
subdomain answers 302 to the new one, which is followed (one hop). A redirect
anywhere else (e.g. a custom careers domain serving HTML) is reported as a
404, so the cooldown retires the slug instead of it failing every run.
"""

from __future__ import annotations

import logging
from datetime import datetime

import httpx
from typing import Any, ClassVar, Literal

from pipeline.domain import JobSchema
from pipeline.stages.ingest.sources.client_base import FetchedJobs, PipelineATSClient
from pipeline.stages.ingest.sources.registry import is_valid_slug
from pipeline.stages.ingest.sources.utils import (
    detect_job_type_from_title,
    join_location,
    parse_iso_datetime,
    parse_job_type,
    parse_work_mode,
)

logger = logging.getLogger(__name__)

#: Hops followed within recruitee.com (renamed subdomains, trailing slashes).
MAX_REDIRECTS = 3


def _gone(company_slug: str, reason: str, request: httpx.Request) -> httpx.HTTPStatusError:
    """A board that left Recruitee is reported as 404, so the slug cooldown retires it."""
    return httpx.HTTPStatusError(
        f"{company_slug}: {reason}", request=request, response=httpx.Response(404, request=request)
    )


def _parse_recruitee_datetime(value: str | None) -> datetime | None:
    """Parse Recruitee's ``2026-11-09 15:11:23 UTC`` timestamps."""
    if not value:
        return None
    return parse_iso_datetime(value.replace(" UTC", "+00:00"))


class RecruiteeClient(PipelineATSClient):
    settings_attr: ClassVar[str] = "recruitee_api_url"

    def fetch_jobs(self, company_slug: str) -> list[JobSchema]:
        url = self._jobs_url(company_slug)
        for _ in range(MAX_REDIRECTS + 1):
            try:
                unchanged, payload, etag, body_sha256 = self._fetch_board_payload(company_slug, url)
            except httpx.HTTPStatusError as exc:
                url = self._next_board_url(company_slug, exc)
                continue
            if unchanged is not None:
                return unchanged
            normalized = self._normalize_jobs(company_slug, self._extract_jobs(payload))
            if body_sha256 is not None:
                return FetchedJobs(normalized, etag=etag, body_sha256=body_sha256)
            return normalized
        raise _gone(company_slug, f"more than {MAX_REDIRECTS} redirects", httpx.Request("GET", url))

    @staticmethod
    def _next_board_url(company_slug: str, exc: httpx.HTTPStatusError) -> str:
        """Return the redirect target if it is another Recruitee board, else re-raise."""
        location = exc.response.headers.get("location", "") if exc.response.is_redirect else ""
        if not location:
            raise exc
        target = exc.request.url.join(location)  # Location may be relative
        if target.scheme != "https" or not target.host.endswith(".recruitee.com"):
            raise _gone(company_slug, f"board moved off recruitee.com ({target.host})", exc.request) from exc
        return str(target)

    def _jobs_url(self, company_slug: str) -> str:
        # The slug is a hostname label: a dot or other character would change the host.
        if not is_valid_slug(company_slug, host_label=True):
            raise ValueError(f"invalid recruitee slug {company_slug[:60]!r}")
        return self.base_url.format(slug=company_slug)

    def _extract_jobs(self, payload: Any) -> list[dict[str, Any]]:
        return payload.get("offers", []) if isinstance(payload, dict) else []

    def _normalize_jobs(self, company_slug: str, jobs: list[dict[str, Any]]) -> list[JobSchema]:
        normalized: list[JobSchema] = []
        for job in jobs:
            try:
                normalized.append(self._normalize_job(company_slug, job))
            except Exception as exc:  # noqa: BLE001  # one malformed posting must not fail the whole board
                logger.warning("Skipping malformed recruitee posting for %s: %s", company_slug, exc)
        return normalized

    def _normalize_job(self, company_slug: str, job: dict[str, Any]) -> JobSchema:
        title = (job.get("title") or "").strip()
        city = job.get("city") or None
        state = job.get("state_name") or None
        country = job.get("country") or None
        location = (job.get("location") or "").strip() or join_location(city, state, country)
        description = "\n\n".join(part for part in (job.get("description"), job.get("requirements")) if part)
        return JobSchema(
            source="recruitee",
            title=title,
            company=job.get("company_name") or company_slug,
            location=location,
            city=city,
            state=state,
            country=country,
            apply_url=job.get("careers_url") or job.get("careers_apply_url") or "",
            description_text=description,
            posted_at=_parse_recruitee_datetime(job.get("published_at") or job.get("created_at")),
            job_type=parse_job_type(job.get("employment_type_code")) or detect_job_type_from_title(title),
            work_mode=self._work_mode(job, location),
        )

    @staticmethod
    def _work_mode(job: dict[str, Any], location: str) -> Literal["remote", "hybrid", "on_site"] | None:
        if job.get("remote") is True:
            return "remote"
        if job.get("hybrid") is True:
            return "hybrid"
        if job.get("on_site") is True:
            return "on_site"
        return parse_work_mode(location)
