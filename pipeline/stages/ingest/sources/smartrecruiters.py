"""SmartRecruiters ATS adapter.

The listing ``GET .../companies/{slug}/postings?limit=100&offset=N`` is paged
and has no description, so each posting is hydrated from
``GET .../companies/{slug}/postings/{id}`` (see
``PipelineATSClient._fetch_details``).

Unknown companies return ``200`` with an empty listing rather than 404, so
dead slugs are never put in cooldown; they cost one cheap request per run.
"""

from __future__ import annotations

import logging
from typing import Any, ClassVar, Literal

from pipeline.domain import JobSchema
from pipeline.stages.ingest.sources.client_base import PipelineATSClient
from pipeline.stages.ingest.sources.utils import (
    detect_job_type_from_title,
    join_location,
    parse_iso_datetime,
    parse_job_type,
    parse_work_mode,
)

logger = logging.getLogger(__name__)

PAGE_LIMIT = 100
#: Guard against a listing whose offset never advances. Hitting it raises
#: (failing the board) rather than silently truncating, which would make every
#: posting past the cap look closed.
MAX_PAGES = 500

_SECTION_ORDER = ("jobDescription", "qualifications", "additionalInformation", "companyDescription")


class SmartRecruitersListingTooLarge(RuntimeError):
    pass


class SmartRecruitersClient(PipelineATSClient):
    settings_attr: ClassVar[str] = "smartrecruiters_api_url"

    def _jobs_url(self, company_slug: str) -> str:
        return f"{self.base_url}/{company_slug}/postings"

    def fetch_jobs(self, company_slug: str) -> list[JobSchema]:
        postings = self._list_postings(company_slug)
        details = self._fetch_details(postings, lambda posting: f"{self._jobs_url(company_slug)}/{posting['id']}")
        normalized: list[JobSchema] = []
        for _posting, detail in details:
            try:
                normalized.append(self._normalize_job(company_slug, detail))
            except Exception as exc:  # noqa: BLE001  # one malformed posting must not fail the whole board
                logger.warning("Skipping malformed smartrecruiters posting for %s: %s", company_slug, exc)
        return self._board_jobs(details, normalized)

    def _list_postings(self, company_slug: str) -> list[dict[str, Any]]:
        postings: list[dict[str, Any]] = []
        seen: set[str] = set()
        offset = 0
        for _ in range(MAX_PAGES):
            page = self._get_json(self._jobs_url(company_slug), params={"limit": PAGE_LIMIT, "offset": offset})
            content = page.get("content") if isinstance(page, dict) else None
            if not content:
                return postings
            for posting in content:
                posting_id = str(posting.get("id") or "") if isinstance(posting, dict) else ""
                if posting_id and posting_id not in seen:
                    seen.add(posting_id)
                    postings.append(posting)
            offset += len(content)
            # Stop on a short page, or once totalFound is reached. A full page
            # with totalFound missing keeps paging (until an empty page) rather
            # than truncating, which would make later postings look closed.
            total = page.get("totalFound")
            if len(content) < PAGE_LIMIT or (isinstance(total, int) and offset >= total):
                return postings
        raise SmartRecruitersListingTooLarge(f"{company_slug}: listing exceeds {MAX_PAGES} pages")

    def _normalize_job(self, company_slug: str, detail: dict[str, Any]) -> JobSchema:
        title = (detail.get("name") or "").strip()
        loc = detail.get("location") or {}
        city = loc.get("city") or None
        state = loc.get("region") or None
        country = (loc.get("country") or "").upper() or None
        location = (loc.get("fullLocation") or "").strip() or join_location(city, state, country)
        sections = ((detail.get("jobAd") or {}).get("sections")) or {}
        parts = []
        for key in _SECTION_ORDER:
            section = sections.get(key) or {}
            text = section.get("text")
            if text:
                heading = section.get("title")
                parts.append(f"<h3>{heading}</h3>\n{text}" if heading else text)
        employment = (detail.get("typeOfEmployment") or {}).get("label")
        return JobSchema(
            source="smartrecruiters",
            title=title,
            company=(detail.get("company") or {}).get("name") or company_slug,
            location=location,
            city=city,
            state=state,
            country=country,
            apply_url=detail.get("postingUrl") or detail.get("applyUrl") or "",
            description_text="\n\n".join(parts),
            posted_at=parse_iso_datetime(detail.get("releasedDate")),
            job_type=parse_job_type(employment) or detect_job_type_from_title(title),
            work_mode=self._work_mode(loc, location),
        )

    @staticmethod
    def _work_mode(loc: dict[str, Any], location: str) -> Literal["remote", "hybrid", "on_site"] | None:
        if loc.get("remote") is True:
            return "remote"
        if loc.get("hybrid") is True:
            return "hybrid"
        if loc.get("remote") is False and loc.get("hybrid") is False:
            return "on_site"
        return parse_work_mode(location)
