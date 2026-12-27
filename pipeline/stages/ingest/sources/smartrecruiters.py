"""SmartRecruiters ATS adapter.

The listing ``GET .../companies/{slug}/postings?limit=100&offset=N`` is paged
and has no description, so each posting is hydrated from
``GET .../companies/{slug}/postings/{id}`` (see
``PipelineATSClient._fetch_details``).

Unknown companies return ``200`` with an empty listing rather than 404, so
dead slugs are never put in cooldown; they cost one cheap request per run.

Hydrating every posting on every run made this the slowest source by hours
(about 400,000 detail requests), although almost none change between runs. So
a posting already stored with the same title and release date is not fetched
again: it is returned as an unchanged posting id (see ``ListedJobs``) and the
reconciler keeps its stored entry. Edits that keep the title and release date
are still picked up, because each run also fetches a different ~1/``refresh_days``
of the unchanged postings in full, whatever the run schedule.
"""

from __future__ import annotations

import logging
import re
import zlib
from collections.abc import Set
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from typing import Any, ClassVar, Literal
from urllib.parse import quote

from internnexus_core.text import strip_control_chars

from pipeline.domain import JobSchema
from pipeline.stages.ingest.sources.client_base import DetailResults, ListedJobs, PipelineATSClient
from pipeline.stages.ingest.sources.utils import (
    join_location,
    parse_iso_datetime,
    parse_work_mode,
    resolve_job_type,
)

logger = logging.getLogger(__name__)

PAGE_LIMIT = 100
#: Guard against a listing whose offset never advances. Hitting it raises
#: (failing the board) rather than silently truncating, which would make every
#: posting past the cap look closed.
MAX_PAGES = 500

_SECTION_ORDER = ("jobDescription", "qualifications", "additionalInformation", "companyDescription")

#: The posting id in a stored apply URL (``postingUrl``), e.g.
#: ``https://jobs.smartrecruiters.com/Acme/744000012345678-intern``.
_POSTING_ID_IN_URL = re.compile(r"^https?://jobs\.smartrecruiters\.com/[^/?#]+/(\d+)")


def posting_id_from_apply_url(apply_url: str) -> str | None:
    """Return the SmartRecruiters posting id in a stored job's apply URL, if any."""
    match = _POSTING_ID_IN_URL.match(apply_url)
    return match.group(1) if match else None


def posting_signature(slug: str, posting_id: str, released: datetime | None, title: str | None) -> int:
    """Identify one version of a posting by the fields both its listing and its stored job carry.

    Built from the listing before any detail request, and from the stored job
    (``posted_at`` is the release date, ``title`` the name) when priming the
    client, so a match means the posting has not been re-released or renamed.
    Only compared within one process, so Python's salted ``hash`` is fine.
    """
    if released is not None:
        if released.tzinfo is None:
            released = released.replace(tzinfo=timezone.utc)
        released_ms: int | None = round(released.timestamp() * 1000)
    else:
        released_ms = None
    return hash((slug, posting_id, released_ms, (strip_control_chars(title) or "").strip()))


class SmartRecruitersListingTooLarge(RuntimeError):
    pass


class SmartRecruitersClient(PipelineATSClient):
    settings_attr: ClassVar[str] = "smartrecruiters_api_url"
    detail_concurrency: ClassVar[int] = 8

    def __init__(self, timeout_seconds: float = 20.0) -> None:
        super().__init__(timeout_seconds)
        self._known: Set[int] = frozenset()
        self._refresh_days = 0
        self._today = date.today()

    def set_known_postings(self, signatures: Set[int], *, refresh_days: int, today: date | None = None) -> None:
        """Skip detail requests for listed postings matching ``signatures`` (see :func:`posting_signature`).

        A run still fetches about one in every ``refresh_days`` of them in
        full. ``refresh_days`` of 1 or less fetches every posting.
        ``signatures`` is kept, not copied (it can hold ~400,000 entries), and
        is only read, from the fetch threads.
        """
        self._known = signatures if refresh_days > 1 else frozenset()
        self._refresh_days = refresh_days
        self._today = today or date.today()

    def clear_known_postings(self) -> None:
        self._known = frozenset()

    def _due_for_refresh(self, posting_id: str) -> bool:
        """Pick about 1/``refresh_days`` of postings per run day, a different set each day.

        Hashed with the date rather than a fixed rotation (``id % N == day % N``),
        which would refresh the same postings on every run of a weekly schedule.
        Stable within a day, so a resumed run picks the same postings.
        """
        key = zlib.crc32(f"{posting_id}:{self._today.toordinal()}".encode())
        return key % self._refresh_days == 0

    def _is_unchanged(self, company_slug: str, posting: dict[str, Any]) -> bool:
        if not self._known:
            return False
        posting_id = str(posting["id"])
        signature = posting_signature(
            company_slug, posting_id, parse_iso_datetime(posting.get("releasedDate")), posting.get("name")
        )
        return signature in self._known and not self._due_for_refresh(posting_id)

    def _jobs_url(self, company_slug: str) -> str:
        return f"{self.base_url}/{company_slug}/postings"

    def fetch_jobs(self, company_slug: str) -> list[JobSchema]:
        postings = self._list_postings(company_slug)
        to_fetch: list[dict[str, Any]] = []
        unchanged: set[str] = set()
        for posting in postings:
            if self._is_unchanged(company_slug, posting):
                unchanged.add(str(posting["id"]))
            else:
                to_fetch.append(posting)

        def normalize(detail: dict[str, Any]) -> JobSchema | None:
            try:
                return self._normalize_job(company_slug, detail)
            except Exception as exc:  # noqa: BLE001  # one malformed posting must not fail the whole board
                logger.warning("Skipping malformed smartrecruiters posting for %s: %s", company_slug, exc)
                return None

        try:
            details = self._fetch_details(
                to_fetch,
                lambda posting: f"{self._jobs_url(company_slug)}/{quote(str(posting['id']), safe='')}",
                normalize=normalize,
            )
        except Exception:
            if not unchanged:
                raise
            # Every fetched detail failed, but the board listed fine and its
            # other postings are unchanged. Failing the board would stop it
            # verifying (and could get it retired over one broken posting):
            # report the failed postings instead, whose stored entries the
            # reconciler keeps, as for any failed detail.
            logger.warning("All %d smartrecruiters detail request(s) failed for %s", len(to_fetch), company_slug)
            details = DetailResults()
            details.failed = len(to_fetch)
            details.failed_items.extend(to_fetch)
        normalized = [job for _, job in details]
        failed = frozenset(str(posting["id"]) for posting in details.failed_items)
        if not unchanged and not failed:
            return normalized
        return ListedJobs(normalized, unchanged_posting_ids=frozenset(unchanged), failed_posting_ids=failed)

    def _list_postings(self, company_slug: str) -> list[dict[str, Any]]:
        url = self._jobs_url(company_slug)
        first_page = self._get_json(url, params={"limit": PAGE_LIMIT, "offset": 0})
        first_content = first_page.get("content") if isinstance(first_page, dict) else None
        if not first_content:
            return []

        postings: list[dict[str, Any]] = []
        seen: set[str] = set()

        def _append_content(items: Any) -> None:
            if not items:
                return
            for posting in items:
                posting_id = str(posting.get("id") or "") if isinstance(posting, dict) else ""
                if posting_id and posting_id not in seen:
                    seen.add(posting_id)
                    postings.append(posting)

        _append_content(first_content)
        offset = len(first_content)
        total = first_page.get("totalFound") if isinstance(first_page, dict) else None
        if len(first_content) < PAGE_LIMIT or (isinstance(total, int) and offset >= total):
            return postings

        # When totalFound is known, fetch remaining listing pages in parallel
        # instead of serially (a 25k-job board otherwise takes 250+ serial GETs).
        if isinstance(total, int) and total > offset:
            remaining_offsets = list(range(offset, total, PAGE_LIMIT))
            if 1 + len(remaining_offsets) > MAX_PAGES:
                raise SmartRecruitersListingTooLarge(f"{company_slug}: listing exceeds {MAX_PAGES} pages")
            with ThreadPoolExecutor(max_workers=min(self.detail_concurrency, len(remaining_offsets))) as pool:
                pages = list(
                    pool.map(
                        lambda page_offset: self._get_json(url, params={"limit": PAGE_LIMIT, "offset": page_offset}),
                        remaining_offsets,
                    )
                )
            for page in pages:
                _append_content(page.get("content") if isinstance(page, dict) else None)
            return postings

        # Fallback when totalFound is omitted: page sequentially until short/empty.
        for _ in range(MAX_PAGES - 1):
            page = self._get_json(url, params={"limit": PAGE_LIMIT, "offset": offset})
            content = page.get("content") if isinstance(page, dict) else None
            if not content:
                return postings
            _append_content(content)
            offset += len(content)
            if len(content) < PAGE_LIMIT:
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
            job_type=resolve_job_type(title, employment),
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
