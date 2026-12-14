"""Main orchestration for embedding generation pipeline."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING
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
from pipeline.stages.embeddings.batch_records import classify_failures
from pipeline.stages.embeddings.retry_handler import (
    _log_exhausted_retries,
    _process_retry_queue,
)
from pipeline.infra.db import AsyncSessionLocal

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

PARALLEL_BATCHES = 2
MAX_EMPTY_BATCHES = 3
PROGRESS_LOG_EVERY_BATCHES = 5
MAX_RETRY_QUEUE_MULTIPLIER = 5


async def generate_embeddings(
    session: AsyncSession | None = None,
    batch_size: int = 50,
    parallel_batches: int = PARALLEL_BATCHES,
) -> tuple[int, int]:
    """Generate embeddings for jobs without them using parallel processing."""
    logger.info("=" * 60)
    logger.info("STEP 4: Generating embeddings (parallel mode with retry)...")
    logger.info("=" * 60)

    embedder = _initialize_embedder()
    if embedder is None:
        return 0, 0

    if session is not None:
        return await _run_embedding_pipeline(session, embedder, batch_size, parallel_batches)

    async with AsyncSessionLocal() as db:
        return await _run_embedding_pipeline(db, embedder, batch_size, parallel_batches)


def _initialize_embedder() -> EmbeddingService | None:
    """Initialize the embedding service."""
    try:
        embedder = EmbeddingService()
        logger.info("Using OpenAI-compatible embedding API, model: %s", embedder._model)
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
) -> tuple[int, int]:
    """Run the full embedding pipeline."""
    # Upper-bound estimate: the exact count takes minutes on production, and
    # is only run once, for the final stats.
    initial_count = await _get_pending_count_estimate(db)
    logger.info(f"Found up to {initial_count} candidate jobs without embeddings (estimate)")

    if initial_count == 0:
        logger.info("No jobs need embeddings")
        return 0, 0

    effective_parallel_batches = max(1, parallel_batches)
    semaphore = asyncio.Semaphore(effective_parallel_batches)
    total_success, total_errors, total_skipped = 0, 0, 0
    retry_queue: list[tuple[UUID, str, str, int]] = []

    completed = False
    try:
        result = await _process_batches(
            db,
            semaphore,
            embedder,
            batch_size,
            effective_parallel_batches,
            pending_estimate=initial_count,
        )
        total_success, total_errors, total_skipped, retry_queue, _ = result

        if retry_queue:
            total_success, total_errors, total_skipped = await _handle_retries(
                retry_queue,
                embedder,
                db,
                semaphore,
                batch_size,
                effective_parallel_batches,
                total_success,
                total_errors,
                total_skipped,
            )
        completed = True

    except asyncio.CancelledError:
        logger.warning("Embedding generation cancelled. Saving progress...")
        raise
    finally:
        if completed:
            await _log_final_stats(db, total_success, total_errors, total_skipped)
        else:
            # Failing or cancelled: don't spend minutes on the exact count
            # before surfacing the error (e.g. a rejected EMBEDDING_API_KEY).
            _log_progress(initial_count, total_success, total_errors, total_skipped)

        if total_errors > 0:
            logger.info(f"Failed jobs logged to: {_get_failed_jobs_log_path()}")

    return total_success, total_errors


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
) -> tuple[int, int, int, list[tuple[UUID, str, str, int]], bool]:
    """Process all batches of jobs.

    ``pending_estimate`` is the run's initial pending count; progress lines
    derive "remaining" from it by subtraction instead of re-counting.
    """
    total_success, total_errors, total_skipped = 0, 0, 0
    retry_queue: list[tuple[UUID, str, str, int]] = []
    cancelled = False
    batch_num = 0
    consecutive_empty = 0
    batches_since_progress_log = 0
    cursor_id: UUID | None = None

    while True:
        (
            pending_batches,
            batch_num,
            consecutive_empty,
            cursor_id,
            should_break,
        ) = await _collect_pending_batches(
            db,
            semaphore,
            embedder,
            batch_size,
            batch_num,
            consecutive_empty,
            parallel_batches,
            cursor_id,
        )

        if should_break or not pending_batches:
            break

        results = await asyncio.gather(*pending_batches, return_exceptions=True)
        cancelled = _process_results(results, retry_queue, batch_size)

        if cancelled:
            break

        total_success, total_errors, total_skipped = _accumulate_results(
            results, total_success, total_errors, total_skipped, retry_queue, batch_size
        )
        retry_queue_limit = batch_size * parallel_batches * MAX_RETRY_QUEUE_MULTIPLIER
        if len(retry_queue) >= retry_queue_limit:
            logger.warning(
                "Stopping embedding collection early because retry queue reached %d jobs; "
                "provider may be failing systemically",
                len(retry_queue),
            )
            break
        batches_since_progress_log += len(pending_batches)
        if batches_since_progress_log >= PROGRESS_LOG_EVERY_BATCHES:
            _log_progress(pending_estimate, total_success, total_errors, total_skipped)
            batches_since_progress_log = 0

    return total_success, total_errors, total_skipped, retry_queue, cancelled


async def _collect_pending_batches(
    db: AsyncSession,
    semaphore: asyncio.Semaphore,
    embedder: EmbeddingService,
    batch_size: int,
    batch_num: int,
    consecutive_empty: int,
    parallel_batches: int,
    cursor_id: UUID | None,
) -> tuple[list, int, int, UUID | None, bool]:
    """Collect pending batches for processing."""
    pending_batches = []
    should_break = False
    collected_ids: set[UUID] = set()

    for _ in range(max(1, parallel_batches)):
        batch_num += 1
        job_ids = await _fetch_job_ids_batch(
            db,
            batch_size,
            after_id=cursor_id,
            excluded_ids=collected_ids,
        )

        if not job_ids:
            consecutive_empty += 1
            if consecutive_empty >= MAX_EMPTY_BATCHES:
                logger.info("No more jobs to process (empty batches)")
                should_break = True
                break
            continue

        consecutive_empty = 0
        collected_ids.update(job_ids)
        cursor_id = job_ids[-1]
        pending_batches.append(_process_with_semaphore(semaphore, job_ids, embedder, batch_num))

    return pending_batches, batch_num, consecutive_empty, cursor_id, should_break


def _process_results(
    results: list,
    retry_queue: list[tuple[UUID, str, str, int]],
    batch_size: int,
) -> bool:
    """Process batch results and return if cancelled.

    Raises ``EmbeddingAuthError`` if any batch hit one: a rejected API key fails
    every request, so the step (and the run) stops instead of walking the
    whole backlog. Rounds that finished earlier are committed; the failing
    batch's own sub-batch writes are not, and are redone on the next run.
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
            # Some batch implementations report every failed attempt as an
            # error. Retryable attempts are pending work, not final failures.
            total_errors += max(len(permanent_ids), errors - len(retryable_items))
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
