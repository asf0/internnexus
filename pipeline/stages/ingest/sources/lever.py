"""Lever ATS adapter."""

from __future__ import annotations

import logging
from typing import Any, ClassVar

from pipeline.stages.ingest.sources.client_base import PipelineATSClient
from pipeline.stages.ingest.sources.utils import parse_unix_timestamp, parse_job_type, parse_work_mode
from pipeline.domain import JobSchema

logger = logging.getLogger(__name__)


class LeverClient(PipelineATSClient):
    """Enhanced Lever client that extracts all available fields."""

    settings_attr: ClassVar[str] = "lever_api_url"

    def _jobs_url(self, company_slug: str) -> str:
        return f"{self.base_url}/{company_slug}"

    def _request_params(self) -> dict[str, str]:
        return {"mode": "json"}

    def _extract_jobs(self, payload: Any) -> list[dict[str, Any]]:
        return payload

    def _normalize_jobs(self, company_slug: str, jobs: list[dict[str, Any]]) -> list[JobSchema]:
        """Normalize Lever jobs, skipping (not failing the board on) malformed postings."""
        normalized: list[JobSchema] = []

        for job in jobs:
            try:
                normalized.append(self._normalize_job(company_slug, job))
            except Exception as exc:  # noqa: BLE001  # one malformed posting must not fail the whole board
                logger.warning("Skipping malformed lever posting for %s: %s", company_slug, exc)

        return normalized

    def _normalize_job(self, company_slug: str, job: dict[str, Any]) -> JobSchema:
        categories = job.get("categories") or {}
        return JobSchema(
            source="lever",
            title=(job.get("text") or "").strip(),
            company=company_slug,
            location=(categories.get("location") or "").strip(),
            country=job.get("country"),
            apply_url=job.get("applyUrl") or "",
            description_text=job.get("description") or "",
            posted_at=parse_unix_timestamp(job.get("createdAt")),
            job_type=parse_job_type(categories.get("commitment") or ""),
            work_mode=parse_work_mode(job.get("workplaceType") or ""),
        )
