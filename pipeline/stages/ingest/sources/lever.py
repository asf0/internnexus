"""Lever ATS adapter."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, ClassVar

from pipeline.infra.settings import get_settings
from pipeline.stages.ingest.sources.client_base import PipelineATSClient
from pipeline.stages.ingest.sources.utils import parse_unix_timestamp, parse_work_mode, resolve_job_type
from pipeline.domain import JobSchema


class LeverClient(PipelineATSClient):
    """Enhanced Lever client that extracts all available fields."""

    settings_attr: ClassVar[str] = "lever_api_url"
    source_name: ClassVar[str] = "lever"

    def __init__(self, timeout_seconds: float = 20.0, *, eu_slugs: Iterable[str] = ()) -> None:
        super().__init__(timeout_seconds)
        self.eu_base_url = get_settings().lever_eu_api_url
        self.eu_slugs = {slug.lower() for slug in eu_slugs}

    def _jobs_url(self, company_slug: str) -> str:
        base = self.eu_base_url if company_slug.lower() in self.eu_slugs else self.base_url
        return f"{base}/{company_slug}"

    def _request_params(self) -> dict[str, str]:
        return {"mode": "json"}

    def _extract_jobs(self, payload: Any) -> list[dict[str, Any]]:
        if not isinstance(payload, list):
            raise ValueError(f"Expected JSON list from Lever API, got {type(payload).__name__}")
        return payload

    def _normalize_job(self, company_slug: str, job: dict[str, Any]) -> JobSchema | None:
        categories = job.get("categories") or {}
        title = (job.get("text") or "").strip()
        if not title:
            return None
        return JobSchema(
            source="lever",
            title=title,
            company=company_slug,
            location=(categories.get("location") or "").strip(),
            country=job.get("country"),
            apply_url=job.get("applyUrl") or "",
            description_text=job.get("description") or "",
            posted_at=parse_unix_timestamp(job.get("createdAt")),
            job_type=resolve_job_type(title, categories.get("commitment")),
            work_mode=parse_work_mode(job.get("workplaceType") or ""),
        )
