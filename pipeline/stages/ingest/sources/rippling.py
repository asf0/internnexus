"""Rippling ATS adapter.

The listing ``GET .../board/{slug}/jobs`` returns every job but no
description, so each job is hydrated from ``GET .../board/{slug}/jobs/{uuid}``
(see ``PipelineATSClient._fetch_details``). Unknown boards return 404.
"""

from __future__ import annotations

import logging
from typing import Any, ClassVar

from pipeline.domain import JobSchema
from pipeline.stages.ingest.sources.client_base import PipelineATSClient
from pipeline.stages.ingest.sources.utils import (
    detect_job_type_from_title,
    detect_work_mode_from_text,
    parse_iso_datetime,
    parse_job_type,
)

logger = logging.getLogger(__name__)


class RipplingClient(PipelineATSClient):
    settings_attr: ClassVar[str] = "rippling_api_url"

    def _jobs_url(self, company_slug: str) -> str:
        return f"{self.base_url}/{company_slug}/jobs"

    def fetch_jobs(self, company_slug: str) -> list[JobSchema]:
        listing = self._get_json(self._jobs_url(company_slug))
        items = (
            [item for item in listing if isinstance(item, dict) and item.get("uuid")]
            if isinstance(listing, list)
            else []
        )
        details = self._fetch_details(items, lambda item: f"{self._jobs_url(company_slug)}/{item['uuid']}")
        normalized: list[JobSchema] = []
        for item, detail in details:
            try:
                normalized.append(self._normalize_job(company_slug, item, detail))
            except Exception as exc:  # noqa: BLE001  # one malformed posting must not fail the whole board
                logger.warning("Skipping malformed rippling posting for %s: %s", company_slug, exc)
        return self._board_jobs(details, normalized)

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
            job_type=parse_job_type(employment) or detect_job_type_from_title(title),
            work_mode=detect_work_mode_from_text(title, location),
        )
