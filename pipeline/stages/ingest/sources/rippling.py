"""Rippling ATS adapter.

The listing ``GET .../board/{slug}/jobs`` returns every job but no
description, so each job is hydrated from ``GET .../board/{slug}/jobs/{uuid}``
(see ``PipelineATSClient._fetch_details``). Unknown boards return 404.

Just like SmartRecruiters, a posting already stored with the same slug, uuid,
and title need not be hydrated again on every run: it is returned via
``ListedJobs`` as unchanged and refreshed roughly once every ``refresh_days``.
"""

from __future__ import annotations

import logging
import re
import zlib
from collections.abc import Set
from datetime import date
from typing import Any, ClassVar
from urllib.parse import quote

from internnexus_core.text import strip_control_chars

from pipeline.domain import JobSchema
from pipeline.stages.ingest.sources.client_base import DetailResults, ListedJobs, PipelineATSClient
from pipeline.stages.ingest.sources.utils import (
    detect_work_mode_from_text,
    parse_iso_datetime,
    resolve_job_type,
)

logger = logging.getLogger(__name__)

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


class RipplingClient(PipelineATSClient):
    settings_attr: ClassVar[str] = "rippling_api_url"
    detail_concurrency: ClassVar[int] = 8

    def __init__(self, timeout_seconds: float = 20.0) -> None:
        super().__init__(timeout_seconds)
        self._known: Set[int] = frozenset()
        self._refresh_days = 0
        self._today = date.today()

    def set_known_postings(self, signatures: Set[int], *, refresh_days: int, today: date | None = None) -> None:
        """Skip detail requests for listed postings matching ``signatures``."""
        self._known = signatures if refresh_days > 1 else frozenset()
        self._refresh_days = refresh_days
        self._today = today or date.today()

    def clear_known_postings(self) -> None:
        self._known = frozenset()

    def _due_for_refresh(self, posting_id: str) -> bool:
        key = zlib.crc32(f"{posting_id}:{self._today.toordinal()}".encode())
        return key % self._refresh_days == 0

    def _is_unchanged(self, company_slug: str, item: dict[str, Any]) -> bool:
        if not self._known:
            return False
        posting_id = str(item["uuid"])
        signature = posting_signature(company_slug, posting_id, item.get("name"))
        return signature in self._known and not self._due_for_refresh(posting_id)

    def _jobs_url(self, company_slug: str) -> str:
        return f"{self.base_url}/{company_slug}/jobs"

    def fetch_jobs(self, company_slug: str) -> list[JobSchema]:
        listing = self._get_json(self._jobs_url(company_slug))
        items = (
            [item for item in listing if isinstance(item, dict) and item.get("uuid")]
            if isinstance(listing, list)
            else []
        )
        to_fetch: list[dict[str, Any]] = []
        unchanged: set[str] = set()
        for item in items:
            if self._is_unchanged(company_slug, item):
                unchanged.add(str(item["uuid"]))
            else:
                to_fetch.append(item)

        def normalize_item(item: dict[str, Any], detail: dict[str, Any]) -> JobSchema | None:
            try:
                return self._normalize_job(company_slug, item, detail)
            except Exception as exc:  # noqa: BLE001  # one malformed posting must not fail the whole board
                logger.warning("Skipping malformed rippling posting for %s: %s", company_slug, exc)
                return None

        try:
            details = self._fetch_details(
                to_fetch,
                lambda item: f"{self._jobs_url(company_slug)}/{quote(str(item['uuid']), safe='')}",
                normalize_item=normalize_item,
            )
        except Exception:
            if not unchanged:
                raise
            logger.warning("All %d rippling detail request(s) failed for %s", len(to_fetch), company_slug)
            details = DetailResults()
            details.failed = len(to_fetch)
            details.failed_items.extend(to_fetch)

        normalized = [job for _, job in details]
        failed = frozenset(str(item["uuid"]) for item in details.failed_items)
        if not unchanged and not failed:
            return normalized
        return ListedJobs(normalized, unchanged_posting_ids=frozenset(unchanged), failed_posting_ids=failed)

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
