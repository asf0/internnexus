"""Rippling ATS adapter.

The listing ``GET .../board/{slug}/jobs`` returns every job but no
description, so each job is hydrated from ``GET .../board/{slug}/jobs/{uuid}``
(see ``PipelineATSClient._fetch_details``). Unknown boards return 404.

Just like SmartRecruiters, a posting already stored with the same slug, uuid,
and title need not be hydrated again on every run: it is returned via
``ListedJobs`` as unchanged and refreshed roughly once every ``refresh_days``.
"""

from __future__ import annotations

import re
from typing import Any, ClassVar

from internnexus_core.text import strip_control_chars

from pipeline.domain import JobSchema
from pipeline.stages.ingest.sources.client_base import DetailHydratingATSClient
from pipeline.stages.ingest.sources.utils import (
    detect_work_mode_from_text,
    parse_iso_datetime,
    resolve_job_type,
)

#: The posting uuid in a stored Rippling apply URL, e.g.
#: ``https://ats.rippling.com/acme/jobs/7fdb3ecd-a0c7-434c-a90f-a03eec3e0fe1``.
_POSTING_ID_IN_URL = re.compile(r"^https?://ats\.rippling\.com/[^/?#]+/jobs/([^/?#]+)")


def posting_id_from_apply_url(apply_url: str) -> str | None:
    """Return the Rippling posting uuid in a stored job's apply URL, if any."""
    match = _POSTING_ID_IN_URL.match(apply_url)
    return match.group(1) if match else None


def posting_signature(slug: str, posting_id: str, title: str | None) -> int:
    """Identify a Rippling posting by fields shared by its listing and stored row."""
    return hash((slug, posting_id, (strip_control_chars(title) or "").strip()))


class RipplingClient(DetailHydratingATSClient):
    settings_attr: ClassVar[str] = "rippling_api_url"
    source_name: ClassVar[str] = "rippling"

    def _jobs_url(self, company_slug: str) -> str:
        return f"{self.base_url}/{company_slug}/jobs"

    def _list_postings(self, company_slug: str) -> list[dict[str, Any]]:
        listing = self._get_json(self._jobs_url(company_slug))
        return (
            [item for item in listing if isinstance(item, dict) and item.get("uuid")]
            if isinstance(listing, list)
            else []
        )

    def _posting_id(self, item: dict[str, Any]) -> str:
        return str(item["uuid"])

    def _posting_signature(self, company_slug: str, posting_id: str, item: dict[str, Any]) -> int:
        return posting_signature(company_slug, posting_id, item.get("name"))

    def _normalize_detail(self, company_slug: str, item: dict[str, Any], detail: dict[str, Any]) -> JobSchema:
        return self._normalize_job(company_slug, item, detail)

    def _normalize_job(self, company_slug: str, item: dict[str, Any], detail: dict[str, Any]) -> JobSchema:
        title = (detail.get("name") or item.get("name") or "").strip()
        locations = sorted({loc for loc in detail.get("workLocations") or [] if isinstance(loc, str) and loc})
        if not locations:
            label = (item.get("workLocation") or {}).get("label")
            locations = [label] if label else []
        location = "; ".join(locations)
        description = detail.get("description") or {}
        if isinstance(description, dict):
            description_text = "\n\n".join(
                part for part in (description.get("role"), description.get("company")) if part
            )
        else:
            description_text = str(description)
        employment = (detail.get("employmentType") or {}).get("label")
        return JobSchema(
            source="rippling",
            title=title,
            company=detail.get("companyName") or company_slug,
            location=location,
            apply_url=item.get("url") or detail.get("url") or "",
            description_text=description_text,
            posted_at=parse_iso_datetime(detail.get("createdOn")),
            job_type=resolve_job_type(title, employment),
            work_mode=detect_work_mode_from_text(title, location),
        )
