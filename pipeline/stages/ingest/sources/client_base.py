"""Pipeline-local base for synchronous ATS adapters.

Builds on the core HTTP client and reduces each provider adapter to its
distinct pieces: base URL setting, request URL/params, payload extraction,
and per-job normalization.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, ClassVar, TypeVar

import httpx
from internnexus_core.ats import BaseATSClient

from pipeline.infra.settings import get_settings
from pipeline.domain import JobSchema


_Item = TypeVar("_Item")

logger = logging.getLogger(__name__)

#: Detail statuses meaning the posting is gone, not that the request failed.
_GONE_STATUSES = frozenset({404, 410})


class PartialJobList(list[JobSchema]):
    """A board's jobs when some detail requests failed, so postings are missing.

    The missing postings are not known to be closed: the reconciler upserts
    these jobs but deactivates nothing on the board.
    """


class ListedJobs(list[JobSchema]):
    """A board's fetched jobs plus postings it listed but has no fresh detail for.

    ``unchanged_posting_ids`` are postings whose listing matched the stored
    job, so their detail request was skipped. ``failed_posting_ids`` are
    postings whose detail request failed. Both are still listed, so the
    reconciler keeps their stored snapshot entries as they are; postings no
    longer listed are struck as usual. The board is partial while any failed
    posting has no stored entry to keep (see ``board_processing``).
    """

    def __init__(
        self,
        jobs: list[JobSchema],
        *,
        unchanged_posting_ids: frozenset[str] = frozenset(),
        failed_posting_ids: frozenset[str] = frozenset(),
    ) -> None:
        super().__init__(jobs)
        self.unchanged_posting_ids = unchanged_posting_ids
        self.failed_posting_ids = failed_posting_ids


def is_partial(jobs: list[JobSchema]) -> bool:
    """Whether some of a board's postings are missing because their detail requests failed."""
    return isinstance(jobs, PartialJobList) or (isinstance(jobs, ListedJobs) and bool(jobs.failed_posting_ids))


def unchanged_posting_ids(jobs: list[JobSchema]) -> frozenset[str]:
    """Postings the board listed but whose detail request was skipped (see :class:`ListedJobs`)."""
    return jobs.unchanged_posting_ids if isinstance(jobs, ListedJobs) else frozenset()


def failed_posting_ids(jobs: list[JobSchema]) -> frozenset[str]:
    """Postings the board listed but whose detail request failed (see :class:`ListedJobs`)."""
    return jobs.failed_posting_ids if isinstance(jobs, ListedJobs) else frozenset()


class DetailResults(list[tuple[_Item, Any]]):
    """Successful ``(item, detail)`` pairs plus the failed detail requests' items."""

    def __init__(self) -> None:
        super().__init__()
        self.failed = 0
        self.failed_items: list[_Item] = []


class PipelineATSClient(BaseATSClient):
    """Template-method base for pipeline ATS adapters."""

    #: Name of the settings attribute holding this provider's API base URL.
    settings_attr: ClassVar[str]

    def __init__(self, timeout_seconds: float = 20.0) -> None:
        super().__init__(timeout_seconds)
        self.base_url = getattr(get_settings(), self.settings_attr)

    #: Parallel per-job detail requests within one board, for sources whose
    #: listing omits descriptions. Boards themselves are already fetched
    #: ``api.fetch_concurrency`` at a time, so the total is the product.
    detail_concurrency: ClassVar[int] = 4

    def _fetch_details(self, items: Sequence[_Item], url_for: Callable[[_Item], str]) -> DetailResults[_Item]:
        """GET each item's detail URL in parallel, preserving order.

        A 404/410 means the posting closed between the listing and the detail
        request, so that item is dropped. Any other failure (after the shared
        retries) also skips the item but is counted in ``failed``: the posting
        is not known to be closed, so the caller must return its board through
        :meth:`_board_jobs` and the reconciler then deactivates nothing on it.
        If every request fails (and none was gone) the last error propagates
        and the board fails like any failed fetch.
        """
        results: DetailResults[_Item] = DetailResults()
        last_error: Exception | None = None
        if not items:
            return results
        details: list[Any] = [None] * len(items)
        pool = ThreadPoolExecutor(max_workers=min(self.detail_concurrency, len(items)))
        try:
            futures = {pool.submit(self._get_json, url_for(item)): index for index, item in enumerate(items)}
            for future in as_completed(futures):
                index = futures[future]
                try:
                    details[index] = future.result()
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code in _GONE_STATUSES:
                        continue
                    results.failed += 1
                    results.failed_items.append(items[index])
                    last_error = exc
                    logger.warning("Detail request failed; board will not deactivate anything: %s", exc)
                except Exception as exc:  # noqa: BLE001  # counted like an HTTP error
                    results.failed += 1
                    results.failed_items.append(items[index])
                    last_error = exc
                    logger.warning("Detail request failed; board will not deactivate anything: %s", exc)
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
        if last_error is not None and results.failed == len(items):
            # Every detail failed: a provider outage, not a few bad postings.
            raise last_error
        results.extend((item, detail) for item, detail in zip(items, details, strict=True) if detail is not None)
        return results

    @staticmethod
    def _board_jobs(details: DetailResults[Any], jobs: list[JobSchema]) -> list[JobSchema]:
        """Mark ``jobs`` partial when some detail requests failed (see ``PartialJobList``)."""
        return PartialJobList(jobs) if details.failed else jobs

    def fetch_jobs(self, company_slug: str) -> list[JobSchema]:
        """Fetch and normalize all jobs for one company slug."""
        payload = self._get_json(self._jobs_url(company_slug), params=self._request_params())
        return self._normalize_jobs(company_slug, self._extract_jobs(payload))

    def _jobs_url(self, company_slug: str) -> str:
        raise NotImplementedError

    def _request_params(self) -> dict[str, str]:
        return {}

    def _extract_jobs(self, payload: Any) -> list[dict[str, Any]]:
        raise NotImplementedError

    def _normalize_jobs(self, company_slug: str, jobs: list[dict[str, Any]]) -> list[JobSchema]:
        raise NotImplementedError
