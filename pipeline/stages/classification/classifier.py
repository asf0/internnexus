"""LLM-based job classification service orchestrator."""

from __future__ import annotations

import asyncio
import logging
import random
from datetime import datetime, timezone

from pipeline.stages.classification.llm_client import (
    REQUEST_REFUSED,
    ClassificationClient,
    ClassificationError,
    ClassificationTimeoutError,
    RequestRejectedError,
)
from pipeline.stages.classification.response_parser import (  # noqa: F401  # re-exported for existing tests
    _extract_batch_categories,
    _extract_canonical_category,
    _map_category_strict,
    _normalize_slug_token,
)
from pipeline.stages.classification.rejections import (
    MAX_REJECTION_SAMPLES_PER_BATCH,
    _append_rejection_events,
    _extract_rejection_slug_candidates,
    _get_rejection_log_path,  # noqa: F401  # re-exported for existing tests
    _rotate_rejection_logs,  # noqa: F401  # re-exported for existing tests
    _write_unmapped_categories,
)
from pipeline.infra.singletons import SingletonManager
from pipeline.infra.settings import get_settings

logger = logging.getLogger(__name__)


class _RejectionTracker:
    """Accumulate classification rejections for batch-level logging and persistence."""

    def __init__(self) -> None:
        self.reasons: dict[str, int] = {}
        self.samples: dict[str, list[str]] = {}
        self.slug_candidates: set[str] = set()
        self.events: list[dict[str, str]] = []

    def record(self, *, reason: str, title: str, raw_output: str) -> None:
        self.reasons[reason] = self.reasons.get(reason, 0) + 1
        if not raw_output:
            self._add_event(reason, title, "")
            return

        compact = " ".join(raw_output.strip().split())
        samples = self.samples.setdefault(reason, [])
        if len(samples) < MAX_REJECTION_SAMPLES_PER_BATCH:
            samples.append(compact[:180])

        candidates = _extract_rejection_slug_candidates(raw_output)
        if candidates:
            self.slug_candidates.update(candidates)
        else:
            self._add_event(reason, title, compact[:500])

    def _add_event(self, reason: str, title: str, raw_output: str) -> None:
        self.events.append(
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "reason": reason,
                "title": title[:200],
                "raw_output": raw_output,
            }
        )

    def log_and_persist(self) -> None:
        if self.reasons:
            details = ", ".join(f"{k}={v}" for k, v in sorted(self.reasons.items()))
            logger.info("Batch classification rejections: %s", details)
            for reason, samples in self.samples.items():
                if not samples:
                    continue
                logger.info("Batch rejection samples (%s): %s", reason, " | ".join(samples))

        if self.slug_candidates:
            added = _write_unmapped_categories(self.slug_candidates)
            logger.info(
                "Persisted %d rejected slug candidates (%d new)",
                len(self.slug_candidates),
                added,
            )

        if self.events:
            _append_rejection_events(self.events)
            logger.info("Persisted %d non-tokenizable rejection events", len(self.events))


class JobClassifier:
    """Async job classification service using an OpenAI-compatible API."""

    def __init__(
        self,
        model: str | None = None,
        base_url: str | None = None,
        timeout: float | None = None,
        max_concurrent: int | None = None,
    ) -> None:
        """Initialize the classifier.

        Args:
            model: Model name (defaults to settings.classification_model)
            base_url: API URL (defaults to settings.openai_base_url)
            timeout: Request timeout in seconds
            max_concurrent: Maximum concurrent requests for batch processing
        """
        settings = get_settings()
        self._client = ClassificationClient(
            model=model,
            base_url=base_url,
            timeout=timeout,
            max_concurrent=max_concurrent,
            settings=settings,
        )
        self._semaphore: asyncio.Semaphore | None = None

    def _request_slots(self) -> asyncio.Semaphore:
        """Bound LLM requests in flight to ``max_concurrent`` for this classifier.

        Shared by every call, so overlapping ``classify_batch_with_reasons``
        calls (the classify step starts the next group before the current
        one finishes) and individual retries draw from the same slots.
        """
        semaphore = getattr(self, "_semaphore", None)
        if semaphore is None:
            semaphore = asyncio.Semaphore(max(1, int(self._client.max_concurrent)))
            self._semaphore = semaphore
        return semaphore

    @property
    def stop_error(self) -> ClassificationError | None:
        """Why the LLM endpoint is no longer being called, if it is not (see ``ClassificationClient``)."""
        return getattr(self._client, "stop_error", None)

    async def close(self) -> None:
        """Close the underlying HTTP client."""
        await self._client.close()

    async def _classify_job_with_reason(self, title: str, description: str) -> tuple[str | None, str, str]:
        """Classify a single job and return category, reason, and raw output sample."""
        return await self._client.classify_job_with_reason(title, description)

    async def classify_batch_individually_with_reasons(
        self,
        jobs: list[tuple[str, str]],
    ) -> list[tuple[str | None, str, str]]:
        """Classify each job individually; used as fallback path.

        Jobs run concurrently, each taking its own request slot, so a fallback
        for a batch of N jobs spreads over free slots instead of making N
        sequential calls on one.
        """

        async def classify_one(title: str, description: str) -> tuple[str | None, str, str]:
            try:
                async with self._request_slots():
                    return await self._classify_job_with_reason(title, description)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001  # per-job fallback: one failed job should not stop the rest
                logger.exception("Error classifying job '%s'", title)
                return None, "unexpected_error", ""

        return list(await asyncio.gather(*(classify_one(title, description) for title, description in jobs)))

    async def _retry_missing_individually(
        self,
        chunk: list[tuple[str, str]],
        chunk_results: list[tuple[str | None, str, str]],
    ) -> list[tuple[str | None, str, str]]:
        """Classify jobs the model left out of a parseable batch reply one by one."""
        missing = [
            index for index, (_category, reason, _raw) in enumerate(chunk_results) if reason == "missing_batch_result"
        ]
        if not missing:
            return chunk_results
        logger.info("Batch reply omitted %d of %d jobs; retrying them individually", len(missing), len(chunk))
        retried = await self.classify_batch_individually_with_reasons([chunk[index] for index in missing])
        results = list(chunk_results)
        for index, result in zip(missing, retried, strict=True):
            results[index] = result
        return results

    async def _classify_chunk_with_fallback(
        self, chunk: list[tuple[str, str]], batch_size: int
    ) -> list[tuple[str | None, str, str]]:
        """Classify one prompt batch, falling back to per-job classification.

        Only when smaller requests can help: the reply was not parseable, the
        endpoint refused the batch itself or did not answer it in time, but did
        answer one of its jobs. Any other failure (outage, rate limit, rejected
        credentials) would hit every per-job request too, so the whole chunk is
        left pending.
        """
        try:
            if len(chunk) == 1 or batch_size == 1:
                return await self.classify_batch_individually_with_reasons(chunk)
            async with self._request_slots():
                try:
                    chunk_results = await self._client.classify_prompt_batch_with_reasons(chunk)
                except (ClassificationTimeoutError, RequestRejectedError) as exc:
                    # In the same slot: a new one would queue behind other
                    # batches, which would all fail the same way first.
                    # A random one: if it fails too, the others must not wait for
                    # the same job on every run.
                    logger.warning("Batch of %d jobs failed; trying one of them alone: %s", len(chunk), exc)
                    tried = random.randrange(len(chunk))
                    trial = await self._classify_job_with_reason(*chunk[tried])
                    if trial[1] in {"http_or_timeout_error", "unexpected_error"}:
                        raise
                    chunk_results = None
            if chunk_results is None:
                rest = await self.classify_batch_individually_with_reasons(chunk[:tried] + chunk[tried + 1 :])
                return [*rest[:tried], trial, *rest[tried:]]
            if any(
                reason in {"invalid_json", "invalid_json_shape"}
                for _category, reason, _raw in chunk_results
            ):
                logger.warning(
                    "Batch classification response was not parseable for %d jobs; retrying individually",
                    len(chunk),
                )
                return await self.classify_batch_individually_with_reasons(chunk)
            return await self._retry_missing_individually(chunk, chunk_results)
        except asyncio.CancelledError:
            raise
        except ClassificationError as exc:
            logger.warning("Batch classification failed; %d jobs stay pending: %s", len(chunk), exc)
            return [(None, "http_or_timeout_error", "")] * len(chunk)
        except Exception:  # noqa: BLE001  # one failed batch should not stop the rest
            logger.exception("Unexpected batch classification error; %d jobs stay pending", len(chunk))
            return [(None, "unexpected_error", "")] * len(chunk)

    async def classify_batch_with_reasons(self, jobs: list[tuple[str, str]]) -> list[tuple[str | None, str]]:
        """Classify multiple jobs using true prompt batching with fallback.

        Args:
            jobs: List of (title, description) tuples

        Returns:
            List of (category slug or None, reason) in input order
        """
        if not jobs:
            return []

        batch_size = max(1, min(self._client.batch_size, len(jobs)))
        completed = 0

        async def classify_chunk(
            start_index: int,
            chunk: list[tuple[str, str]],
        ) -> list[tuple[int, str | None, str, str]]:
            nonlocal completed
            # Request slots are taken per LLM call inside, from the classifier's
            # shared semaphore (see _request_slots).
            chunk_results = await self._classify_chunk_with_fallback(chunk, batch_size)
            completed += len(chunk)
            if completed % 50 == 0 or completed == len(jobs):
                logger.info("Classification progress: %d/%d", completed, len(jobs))

            return [
                (start_index + offset, category, reason, raw_output)
                for offset, (category, reason, raw_output) in enumerate(chunk_results)
            ]

        tasks = [
            classify_chunk(start_index, jobs[start_index : start_index + batch_size])
            for start_index in range(0, len(jobs), batch_size)
        ]

        try:
            chunked_results = await asyncio.gather(*tasks)
        except asyncio.CancelledError:
            logger.warning("Batch classification cancelled")
            raise

        results_with_idx = [item for chunk in chunked_results for item in chunk]
        if not getattr(self._client, "has_replied", False):
            # An endpoint that never answered refuses everything (e.g. a wrong
            # model name): that must not count against the jobs.
            results_with_idx = [
                (idx, category, "http_or_timeout_error" if reason == REQUEST_REFUSED else reason, raw)
                for idx, category, reason, raw in results_with_idx
            ]
        results: list[tuple[str | None, str]] = [(None, "empty_response")] * len(jobs)
        tracker = _RejectionTracker()
        for idx, result, reason, raw_output in results_with_idx:
            results[idx] = (result, reason)
            if result is None:
                tracker.record(reason=reason, title=jobs[idx][0], raw_output=raw_output)

        success_count = sum(1 for category, _reason in results if category is not None)
        logger.info(
            "Batch classification complete: %d/%d successful (prompt_batch_size=%d)",
            success_count,
            len(jobs),
            batch_size,
        )
        tracker.log_and_persist()

        return results


_classifier = SingletonManager(
    factory=JobClassifier,
    aclose=lambda classifier: classifier.close(),
)


def get_classifier() -> JobClassifier:
    """Get or create the job classifier instance."""
    return _classifier.get()


async def reset_classifier_async() -> None:
    """Reset the classifier singleton and await close (for cleanup)."""
    await _classifier.aclose()
