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
    #: Share of a board's detail requests that may fail (after retries) before
    #: the whole board fails; at least one is always tolerated. A posting whose
    #: detail persistently errors must not keep its source incomplete forever,
    #: since any incomplete source pauses stale-job cleanup for every source.
    detail_failure_tolerance: ClassVar[float] = 0.05

    def _fetch_details(self, items: Sequence[_Item], url_for: Callable[[_Item], str]) -> list[tuple[_Item, Any]]:
        """GET each item's detail URL in parallel, preserving order.

        A 404/410 means the posting closed between the listing and the detail
        request, so that item is dropped. Other failures (after the shared
        retries) drop the item too, up to ``detail_failure_tolerance``; past
        that the remaining requests are cancelled and the error propagates,
        failing the board so the reconciler keeps its previous jobs instead of
        writing a mostly empty board.
        """
        if not items:
            return []
        allowed_failures = max(1, int(len(items) * self.detail_failure_tolerance))
        results: list[Any] = [None] * len(items)
        failures = 0
        pool = ThreadPoolExecutor(max_workers=min(self.detail_concurrency, len(items)))
        try:
            futures = {pool.submit(self._get_json, url_for(item)): index for index, item in enumerate(items)}
            for future in as_completed(futures):
                index = futures[future]
                try:
                    results[index] = future.result()
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code in _GONE_STATUSES:
                        continue
                    failures += 1
                    if failures > allowed_failures:
                        raise
                    logger.warning("Dropping posting after detail request failed: %s", exc)
                except Exception as exc:  # noqa: BLE001  # counted against the tolerance like an HTTP error
                    failures += 1
                    if failures > allowed_failures:
                        raise
                    logger.warning("Dropping posting after detail request failed: %s", exc)
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
        return [(item, detail) for item, detail in zip(items, results, strict=True) if detail is not None]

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
