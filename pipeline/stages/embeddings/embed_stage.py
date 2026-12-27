"""Main orchestration for embedding generation pipeline."""

from __future__ import annotations

import asyncio
import inspect
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import UUID

from internnexus_core.embedding import EmbeddingAuthError
from pipeline.infra.embedding import QueryEmbeddingService as EmbeddingService
from pipeline.stages.embeddings.batch_embedder import (
    _fetch_job_ids_batch,
    _get_failed_jobs_log_path,
    _get_pending_count_estimate,
    _get_remaining_count,
    _process_with_semaphore,
)
from pipeline.stages.embeddings.batch_records import BatchResult, classify_failures
from pipeline.stages.embeddings.retry_handler import (
    _log_exhausted_retries,
    _process_retry_queue,
)
from pipeline.infra.db import AsyncSessionLocal
from pipeline.infra.settings import get_settings

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

PARALLEL_BATCHES = 8
PROGRESS_LOG_EVERY_BATCHES = 5
MAX_RETRY_QUEUE_MULTIPLIER = 5


@dataclass
class _EmbeddingCounters:
    success: int = 0
    errors: int = 0
    skipped: int = 0


async def generate_embeddings(
    session: AsyncSession | None = None,
    batch_size: int = 64,
    parallel_batches: int = PARALLEL_BATCHES,
    *,
    log_exact_remaining: bool = True,
    quiet_when_empty: bool = False,
    stop_event: asyncio.Event | None = None,
) -> tuple[int, int]:
    """Generate embeddings for jobs without them using parallel processing.

    When ``stop_event`` is set the sweep starts no new batch and skips the retry
    queue, so it ends once the batches already running finish; what is left
    stays pending for the next sweep or the embed step.
    """
    if not quiet_when_empty:
        logger.info("=" * 60)
        logger.info("STEP 4: Generating embeddings (parallel mode with retry)...")
        logger.info("=" * 60)

    embedder = _initialize_embedder()
    if embedder is None:
        return 0, 0
    if not quiet_when_empty and hasattr(embedder, "_model"):
        logger.info("Using OpenAI-compatible embedding API, model: %s", embedder._model)

    extra: dict[str, Any] = {}
    if not log_exact_remaining:
        extra["log_exact_remaining"] = False
    if quiet_when_empty:
        extra["quiet_when_empty"] = True
    if stop_event is not None:
        extra["stop_event"] = stop_event

    if session is not None:
        return await _run_embedding_pipeline(session, embedder, batch_size, parallel_batches, **extra)

    async with AsyncSessionLocal() as db:
        return await _run_embedding_pipeline(db, embedder, batch_size, parallel_batches, **extra)


def _initialize_embedder() -> EmbeddingService | None:
    """Initialize the embedding service."""
    try:
        embedder = EmbeddingService()
        return embedder
    except EmbeddingAuthError:
        # An unusable EMBEDDING_API_KEY is a configuration error: fail the
        # step instead of silently skipping embeddings.
        raise
    except Exception:  # noqa: BLE001  # embedder init failure reported as unhealthy; pipeline can still run
        logger.exception("Failed to initialize embedding service")
        return None


async def _run_embedding_pipeline(
    db: AsyncSession,
    embedder: EmbeddingService,
    batch_size: int,
    parallel_batches: int,
    *,
    log_exact_remaining: bool = True,
    quiet_when_empty: bool = False,
    stop_event: asyncio.Event | None = None,
) -> tuple[int, int]:
    """Run the full embedding pipeline."""
    # Upper-bound estimate: the exact count takes minutes on production, and
    # is only run once, for the final stats.
    initial_count = await _get_pending_count_estimate(db)
    if initial_count == 0:
        if quiet_when_empty:
            logger.debug("No jobs need embeddings")
        else:
            logger.info("Found up to 0 candidate jobs without embeddings (estimate)")
            logger.info("No jobs need embeddings")
        return 0, 0
    if quiet_when_empty:
        logger.debug("Found up to %d candidate jobs without embeddings (estimate)", initial_count)
    else:
        logger.info(f"Found up to {initial_count} candidate jobs without embeddings (estimate)")

    effective_parallel_batches = _bounded_parallelism(parallel_batches)
    semaphore = asyncio.Semaphore(effective_parallel_batches)
    counters = _EmbeddingCounters()
    retry_queue: list[tuple[UUID, str, str, int]] = []

    completed = False
    try:
        # Forwarded only when given, so callers and test doubles that predate it keep working.
        batch_extra: dict[str, Any] = {}
        if stop_event is not None:
            batch_extra["stop_event"] = stop_event
        if quiet_when_empty:
            batch_extra["quiet_when_empty"] = True
        if "counters" in inspect.signature(_process_batches).parameters:
            batch_extra["counters"] = counters
        result = await _process_batches(
            db,
            semaphore,
            embedder,
            batch_size,
            effective_parallel_batches,
            pending_estimate=initial_count,
            **batch_extra,
        )
        counters.success, counters.errors, counters.skipped, retry_queue, cancelled = result

        if cancelled:
            logger.warning("Embedding batches were cancelled; skipping retry queue")
        elif retry_queue and stop_event is not None and stop_event.is_set():
            # Stopped on request: the failed jobs are still unembedded and are
            # picked up by the next sweep or the embed step.
            logger.info("Embedding sweep stopped on request; deferring %d retry(ies)", len(retry_queue))
        elif retry_queue:
            counters.success, counters.errors, counters.skipped = await _handle_retries(
                retry_queue,
                embedder,
                db,
                semaphore,
                batch_size,
                effective_parallel_batches,
                counters.success,
                counters.errors,
                counters.skipped,
            )
        completed = not cancelled

    except asyncio.CancelledError:
        logger.warning("Embedding generation cancelled. Saving progress...")
        raise
    finally:
        if completed and log_exact_remaining:
            await _log_final_stats(db, counters.success, counters.errors, counters.skipped)
        elif completed:
            if counters.success or counters.errors or counters.skipped:
                logger.info(
                    "Background embedding sweep complete: %d success, %d errors, %d skipped",
                    counters.success,
                    counters.errors,
                    counters.skipped,
                )
        else:
            # Failing or cancelled: don't spend minutes on the exact count
            # before surfacing the error (e.g. a rejected API key).
            _log_progress(initial_count, counters.success, counters.errors, counters.skipped)

        if counters.errors > 0:
            logger.info(f"Failed jobs logged to: {_get_failed_jobs_log_path()}")

    return counters.success, counters.errors


def _bounded_parallelism(parallel_batches: int) -> int:
    """Cap in-flight batches so each, plus the cursor session and the run lock's connection, gets a DB connection.

    Every batch holds a pooled connection while its embeddings are computed;
    asking for more batches than the pool allows would leave them waiting on
    the pool (and time out) instead of on the embedding server.
    """
    settings = get_settings()
    pool_limit = max(1, settings.db_pool_size + settings.db_max_overflow - 2)
    if parallel_batches > pool_limit:
        logger.warning(
            "embeddings.parallel_batches=%d exceeds the DB pool (DB_POOL_SIZE + DB_MAX_OVERFLOW - 2 = %d); using %d",
            parallel_batches,
            pool_limit,
            pool_limit,
        )
    return max(1, min(parallel_batches, pool_limit))


async def _handle_retries(
    retry_queue: list[tuple[UUID, str, str, int]],
    embedder: EmbeddingService,
    db: AsyncSession,
    semaphore: asyncio.Semaphore,
    batch_size: int,
    parallel_batches: int,
    total_success: int,
    total_errors: int,
    total_skipped: int,
) -> tuple[int, int, int]:
    """Handle retry queue processing."""
    retry_result = await _process_retry_queue(
        retry_queue,
        embedder,
        db,
        semaphore,
        batch_size,
        parallel_batches=parallel_batches,
    )
    retry_success, retry_errors, retry_skipped, retry_queue = retry_result
    total_success += retry_success
    total_errors += retry_errors
    total_skipped += retry_skipped

    if retry_queue:
        exhausted_errors = await _log_exhausted_retries(retry_queue, db)
        total_errors += exhausted_errors

    return total_success, total_errors, total_skipped


async def _process_batches(
    db: AsyncSession,
    semaphore: asyncio.Semaphore,
    embedder: EmbeddingService,
    batch_size: int,
    parallel_batches: int,
    pending_estimate: int | None = None,
    stop_event: asyncio.Event | None = None,
    quiet_when_empty: bool = False,
    counters: _EmbeddingCounters | None = None,
) -> tuple[int, int, int, list[tuple[UUID, str, str, int]], bool]:
    """Process all batches of jobs in a rolling window.

    Up to ``parallel_batches`` batches are in flight at once, and a new one is
    started as soon as any finishes. The previous form ran fixed rounds and
    waited for the slowest batch of each round (plus its DB write) before
    fetching the next IDs, which left the embedding server idle between
    rounds.

    ``pending_estimate`` is the run's initial pending count; progress lines
    derive "remaining" from it by subtraction instead of re-counting.
    """
    total_success, total_errors, total_skipped = 0, 0, 0
    retry_queue: list[tuple[UUID, str, str, int]] = []
    cancelled = False
    stopping = False
    batch_num = 0
    batches_since_progress_log = 0
    cursor_id: UUID | None = None
    window = max(1, parallel_batches)
    retry_queue_limit = batch_size * window * MAX_RETRY_QUEUE_MULTIPLIER
    in_flight: set[asyncio.Task[BatchResult]] = set()

    try:
        while True:
            if not stopping and stop_event is not None and stop_event.is_set():
                logger.info("Embedding sweep stopping at a batch boundary on request")
                stopping = True
            while not stopping and len(in_flight) < window:
                # The cursor only moves forward, so an empty fetch means the
                # candidates are exhausted for this run.
                job_ids = await _fetch_job_ids_batch(db, batch_size, after_id=cursor_id)
                if not job_ids:
                    if quiet_when_empty and batch_num == 0:
                        logger.debug("No more jobs to process")
                    else:
                        logger.info("No more jobs to process")
                    stopping = True
                    break
                cursor_id = job_ids[-1]
                batch_num += 1
                in_flight.add(asyncio.create_task(_process_with_semaphore(semaphore, job_ids, embedder, batch_num)))

            if not in_flight:
                break

            done, in_flight = await asyncio.wait(in_flight, return_when=asyncio.FIRST_COMPLETED)
            results = [_task_outcome(task) for task in done]
            if _process_results(results, retry_queue, batch_size):
                # Let the batches already running finish; start no new ones.
                cancelled = True
                stopping = True

            total_success, total_errors, total_skipped = _accumulate_results(
                results, total_success, total_errors, total_skipped, retry_queue, batch_size
            )
            if counters is not None:
                counters.success = total_success
                counters.errors = total_errors
                counters.skipped = total_skipped
            if not stopping and len(retry_queue) >= retry_queue_limit:
                logger.warning(
                    "Stopping embedding collection early because retry queue reached %d jobs; "
                    "provider may be failing systemically",
                    len(retry_queue),
                )
                stopping = True
            batches_since_progress_log += len(done)
            if batches_since_progress_log >= PROGRESS_LOG_EVERY_BATCHES:
                _log_progress(pending_estimate, total_success, total_errors, total_skipped)
                batches_since_progress_log = 0
    finally:
        # Only reached with tasks left on an error (a rejected API key, a failed
        # cursor fetch) or when this coroutine is cancelled: stop them before
        # the caller moves on.
        for task in in_flight:
            task.cancel()
        if in_flight:
            await asyncio.gather(*in_flight, return_exceptions=True)

    return total_success, total_errors, total_skipped, retry_queue, cancelled


def _task_outcome(task: asyncio.Task[BatchResult]) -> BatchResult | BaseException:
    """Return a finished batch task's result, or the exception it ended with."""
    if task.cancelled():
        return asyncio.CancelledError()
    return task.exception() or task.result()


def _process_results(
    results: list,
    retry_queue: list[tuple[UUID, str, str, int]],
    batch_size: int,
) -> bool:
    """Process batch results and return if cancelled.

    Raises ``EmbeddingAuthError`` if any batch hit one: a rejected API key fails
    every request, so the step (and the run) stops instead of walking the
    whole backlog. Batches that finished earlier are committed; the failing
    batch's uncommitted writes, and those of batches still running (which are
    cancelled), are redone on the next run.
    """
    del retry_queue, batch_size
    for result in results:
        if isinstance(result, EmbeddingAuthError):
            raise result
    for result in results:
        if isinstance(result, asyncio.CancelledError):
            return True
        if isinstance(result, BaseException):
            logger.error(f"Batch failed with exception: {result}")
    return False


def _accumulate_results(
    results: list,
    total_success: int,
    total_errors: int,
    total_skipped: int,
    retry_queue: list[tuple[UUID, str, str, int]],
    batch_size: int,
) -> tuple[int, int, int]:
    """Accumulate results from batch processing."""
    for result in results:
        if isinstance(result, BaseException):
            if not isinstance(result, asyncio.CancelledError):
                total_errors += batch_size
        else:
            success, errors, skipped, failed = result
            total_success += success
            total_skipped += skipped
            retryable_items, permanent_ids = classify_failures(failed)
            retry_queue.extend(
                (job_id, error_type, message, 0) for job_id, error_type, message in retryable_items
            )
            total_errors += errors + len(permanent_ids)
    return total_success, total_errors, total_skipped


def _log_progress(
    pending_estimate: int | None, total_success: int, total_errors: int, total_skipped: int
) -> None:
    """Log current progress without touching the database.

    Re-counting here ran the exact pending count (regex cleanup over every
    pending description, ~3 minutes on production) every few batches, so the
    step spent over 90% of its time counting instead of embedding.
    """
    if pending_estimate is None:
        remaining = "unknown"
    else:
        processed = total_success + total_errors + total_skipped
        remaining = f"~{max(0, pending_estimate - processed)}"
    logger.info(
        f"Progress: {total_success} embedded, {total_errors} errors, {total_skipped} skipped, {remaining} remaining"
    )


async def _log_final_stats(
    db: AsyncSession,
    total_success: int,
    total_errors: int,
    total_skipped: int,
) -> None:
    """Log final statistics."""
    final_remaining = await _get_remaining_count(db)
    logger.info(
        f"Embedding complete: {total_success} success, {total_errors} errors, "
        f"{total_skipped} skipped, {final_remaining} still remaining"
    )
