"""Pipeline-local base for synchronous ATS adapters.

Builds on the core HTTP client and reduces each provider adapter to its
distinct pieces: base URL setting, request URL/params, payload extraction,
and per-job normalization.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
import logging
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, as_completed, wait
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


class UnchangedBoard(list[JobSchema]):
    """Marker returned when HTTP 304 or an identical raw response body matched a cached settled board."""

    def __init__(
        self,
        *,
        expected_board_hash: str,
        job_count: int,
        etag: str | None = None,
        body_sha256: str | None = None,
    ) -> None:
        super().__init__()
        self.expected_board_hash = expected_board_hash
        self.job_count = job_count
        self.etag = etag
        self.body_sha256 = body_sha256


class FetchedJobs(list[JobSchema]):
    """Normalized board jobs carrying the response ETag and raw-body SHA-256."""

    def __init__(
        self,
        jobs: list[JobSchema],
        *,
        etag: str | None = None,
        body_sha256: str | None = None,
    ) -> None:
        super().__init__(jobs)
        self.etag = etag
        self.body_sha256 = body_sha256


def unchanged_board_info(jobs: list[JobSchema]) -> tuple[str, int] | None:
    """Return ``(expected_board_hash, job_count)`` when ``jobs`` is an :class:`UnchangedBoard`."""
    if isinstance(jobs, UnchangedBoard):
        return jobs.expected_board_hash, jobs.job_count
    return None


def response_fingerprint(jobs: list[JobSchema]) -> tuple[str | None, str | None]:
    """Return ``(etag, body_sha256)`` captured for a single-request board fetch."""
    if isinstance(jobs, (UnchangedBoard, FetchedJobs)):
        return jobs.etag, jobs.body_sha256
    return None, None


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
        self._response_cache_enabled = False
        self._response_cache: Mapping[str, Mapping[str, Any]] = {}

    def enable_response_cache(self, entries: Mapping[str, Mapping[str, Any]]) -> None:
        """Enable ETag / raw-body hash short-circuiting using DB-verified entries."""
        self._response_cache_enabled = True
        self._response_cache = entries

    def clear_response_cache(self) -> None:
        self._response_cache_enabled = False
        self._response_cache = {}

    #: Parallel per-job detail requests within one board, for sources whose
    #: listing omits descriptions. Boards themselves are already fetched
    #: ``api.fetch_concurrency`` at a time, so the total is the product.
    detail_concurrency: ClassVar[int] = 4

    def _detail_futures(
        self,
        pool: ThreadPoolExecutor,
        items: Sequence[_Item],
        url_for: Callable[[_Item], str],
        bounded: bool,
    ) -> Iterator[tuple[int, Future[Any]]]:
        """Keep at most a window of requests queued or awaiting consumption."""
        if not bounded:
            futures = {pool.submit(self._get_json, url_for(item)): index for index, item in enumerate(items)}
            for future in as_completed(futures):
                yield futures[future], future
            return

        window = 2 * self.detail_concurrency
        pending: dict[Future[Any], int] = {}
        next_index = 0
        while pending or next_index < len(items):
            while len(pending) < window and next_index < len(items):
                pending[pool.submit(self._get_json, url_for(items[next_index]))] = next_index
                next_index += 1
            done, _ = wait(pending, return_when=FIRST_COMPLETED)
            while done:
                future = done.pop()
                yield pending.pop(future), future

    def _fetch_details(
        self,
        items: Sequence[_Item],
        url_for: Callable[[_Item], str],
        *,
        normalize: Callable[[Any], JobSchema | None] | None = None,
        normalize_item: Callable[[_Item, Any], JobSchema | None] | None = None,
    ) -> DetailResults[_Item]:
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
            # Large boards can discard raw responses as they arrive. Keep the
            # existing eager scheduling for clients that consume raw details.
            bounded = normalize is not None or normalize_item is not None
            for index, future in self._detail_futures(pool, items, url_for, bounded=bounded):
                try:
                    detail = future.result()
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
                else:
                    if detail is None:
                        details[index] = None
                    elif normalize_item is not None:
                        details[index] = normalize_item(items[index], detail)
                    elif normalize is not None:
                        details[index] = normalize(detail)
                    else:
                        details[index] = detail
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

    def _fetch_board_payload(
        self,
        company_slug: str,
        url: str,
        params: Mapping[str, Any] | None = None,
    ) -> tuple[UnchangedBoard | None, Any, str | None, str | None]:
        """Fetch one single-request board JSON payload, honouring the response cache when enabled."""
        if not self._response_cache_enabled:
            return None, self._get_json(url, params=params), None, None
        cached = self._response_cache.get(company_slug)
        not_modified, payload, etag, body_sha256 = self._get_json_conditional(
            url,
            params=params,
            etag=cached.get("etag") if cached else None,
            body_sha256=cached.get("body_sha256") if cached else None,
        )
        if not_modified and cached is not None:
            return (
                UnchangedBoard(
                    expected_board_hash=str(cached["board_hash"]),
                    job_count=int(cached["job_count"]),
                    etag=etag,
                    body_sha256=body_sha256,
                ),
                None,
                etag,
                body_sha256,
            )
        return None, payload, etag, body_sha256

    def fetch_jobs(self, company_slug: str) -> list[JobSchema]:
        """Fetch and normalize all jobs for one company slug."""
        unchanged, payload, etag, body_sha256 = self._fetch_board_payload(
            company_slug,
            self._jobs_url(company_slug),
            params=self._request_params(),
        )
        if unchanged is not None:
            return unchanged
        normalized = self._normalize_jobs(company_slug, self._extract_jobs(payload))
        if body_sha256 is not None:
            return FetchedJobs(normalized, etag=etag, body_sha256=body_sha256)
        return normalized

    def _jobs_url(self, company_slug: str) -> str:
        raise NotImplementedError

    def _request_params(self) -> dict[str, str]:
        return {}

    def _extract_jobs(self, payload: Any) -> list[dict[str, Any]]:
        raise NotImplementedError

    def _normalize_jobs(self, company_slug: str, jobs: list[dict[str, Any]]) -> list[JobSchema]:
        raise NotImplementedError
