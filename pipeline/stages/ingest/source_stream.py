"""Concurrent per-source board fetching and fetch-result construction.

This module turns a source's slug list into a stream of ``BoardFetchResult``
values, preserving company-board boundaries so the reconciler can retain an
old board on transient failure without writing every other board.
"""

from __future__ import annotations

import asyncio
import logging
import time
import zlib
from collections.abc import AsyncGenerator, Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import aclosing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from pipeline.domain import JobSchema
from pipeline.domain.sync_result import SourceFetchStats
from pipeline.infra.pipeline_config import get_config
from pipeline.stages.ingest.fetch_one import SlugFetchError, fetch_one
from pipeline.stages.ingest.sources.client_base import (
    failed_posting_ids,
    is_partial,
    response_fingerprint,
    unchanged_board_info,
    unchanged_posting_ids,
)
from pipeline.stages.ingest.slug_cooldown import (
    load_slug_404_cache,
    partition_cooldown_slugs,
    save_source_404_cache,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class BoardFetchResult:
    source: str
    slug: str
    jobs: list[JobSchema]
    error: SlugFetchError | None = None
    # Some postings are missing because their detail requests failed (not
    # because they closed): upsert what is here, deactivate nothing.
    partial: bool = False
    # Postings listed but not fetched again because the stored job is
    # unchanged (see ``ListedJobs``); their stored snapshot entries are kept.
    unchanged_posting_ids: frozenset[str] = frozenset()
    # Postings listed but whose detail request failed: like unchanged ones,
    # their stored snapshot entries are kept (see ``board_processing``).
    failed_posting_ids: frozenset[str] = frozenset()
    # Set when HTTP 304 or an identical raw response body matched a DB-verified
    # settled snapshot (skips JSON decode, normalization, and hashing).
    unchanged_board_hash: str | None = None
    unchanged_job_count: int = 0
    response_etag: str | None = None
    response_body_sha256: str | None = None
    # False when no request was made for this board this run: a settled board
    # not due for a refresh, or a slug inside its confirmed-404 cooldown. Such
    # a result says nothing about the board, so it must not verify it.
    requested: bool = True


#: Above this share of a source's boards failing transiently, the provider is
#: down or blocking us and a second pass is skipped (2026-12-15 Greenhouse: 21%).
SECOND_PASS_MAX_FAILED_RATIO = 0.5


def _due_for_refresh(
    source_name: str, slug: str, last_verified_at: datetime | None, refresh_days: int, now: datetime
) -> bool:
    """Return whether a settled board is due for a fresh HTTP check.

    Based on the board's age, not the calendar, so it holds for any run
    schedule: the first run ``refresh_days`` after the last verification always
    fetches the board. Up to half the interval is taken off by a stable
    per-slug amount, which spreads out boards verified at the same time.
    """
    if last_verified_at is None:
        return True
    interval = timedelta(days=refresh_days)
    jitter = interval / 2 * (zlib.crc32(f"{source_name.lower()}:{slug}".encode()) / 2**32)
    return now - last_verified_at >= interval - jitter


def _skipped_retry_error(source_name: str, slug: str, run_id: str | None) -> SlugFetchError:
    return {
        "step": "ingest",
        "source": source_name.lower(),
        "slug": slug,
        "run_id": run_id,
        "error_type": "http_error",
        "status_code": None,
        "message": "transient failure; second pass skipped because most of the source failed",
    }


def is_transient_fetch_error(error: SlugFetchError) -> bool:
    """A failure worth retrying later in the run: a rate limit, a 5xx, or a transport error.

    Other exceptions (e.g. a board whose payload fails to normalize) would
    fail the same way again, so they are not retried.
    """
    if error.get("error_type") == "transport_error":
        return True
    status = error.get("status_code")
    return error.get("error_type") == "http_error" and isinstance(status, int) and (status == 429 or status >= 500)


def log_suppressed_slugs(
    source_name: str, stats: SourceFetchStats, transient_suppressed_count: int, retired_suppressed_count: int
) -> None:
    if transient_suppressed_count > 0:
        # Cooldown entries represent boards we did not observe this run. Keep
        # the source incomplete so their existing jobs cannot be deleted.
        for _ in range(transient_suppressed_count):
            stats.record_error("http_404")
        logger.info(
            "%s: preserving %d slug(s) during first-404 cooldown",
            source_name,
            transient_suppressed_count,
        )
    if retired_suppressed_count > 0:
        logger.info(
            "%s: suppressing %d slug(s) after confirmed 404",
            source_name,
            retired_suppressed_count,
        )


def retired_board_result(source_name: str, slug: str, run_id: str | None) -> BoardFetchResult:
    return BoardFetchResult(
        source=source_name.lower(),
        slug=slug,
        jobs=[],
        error={
            "step": "ingest",
            "source": source_name.lower(),
            "slug": slug,
            "run_id": run_id,
            "error_type": "http_404_confirmed",
            "status_code": 404,
        },
        requested=False,
    )


def log_fetch_errors(source_name: str, fetch_errors: list[SlugFetchError], run_id: str | None) -> None:
    if not fetch_errors:
        return
    per_source: dict[str, int] = {}
    for error in fetch_errors:
        per_source[error["source"]] = per_source.get(error["source"], 0) + 1
        if error["error_type"] not in {"http_404", "http_404_confirmed"}:
            logger.warning(
                "Slug fetch failed: source=%s slug=%s status=%s type=%s",
                error["source"],
                error["slug"],
                error.get("status_code"),
                error["error_type"],
                extra={
                    "step": error["step"],
                    "source": error["source"],
                    "slug": error["slug"],
                    "run_id": error.get("run_id"),
                },
            )
    logger.warning(
        "%s fetch error summary: total=%d per_source=%s",
        source_name,
        len(fetch_errors),
        per_source,
        extra={
            "step": "ingest",
            "source": source_name.lower(),
            "slug": "*",
            "run_id": run_id,
        },
    )


async def fetch_source_jobs_streamed(
    source_name: str,
    slugs: list[str],
    fetch_func: Callable[[str], list[JobSchema]],
    *,
    chunk_size: int,
    api_fetch_concurrency: int,
    not_found_cooldown_hours: int,
    run_id: str | None = None,
    stats: SourceFetchStats | None = None,
    not_found_source_ratio: float | None = None,
    not_found_source_min_slugs: int | None = None,
    settled_empty_boards: Mapping[str, datetime | None] | None = None,
    empty_board_refresh_days: int = 0,
    settled_dormant_boards: Mapping[str, tuple[int, datetime | None]] | None = None,
    dormant_board_refresh_days: int = 0,
    now: datetime | None = None,
) -> AsyncGenerator[BoardFetchResult, None]:
    """Fetch one source concurrently while preserving company-board boundaries.

    Each yielded result is authoritative only for its own slug. This lets the
    snapshot reconciler retain an old board on transient failure without forcing
    writes for every other board in the source.

    ``settled_empty_boards`` maps a slug to its last verification time and
    ``settled_dormant_boards`` to its job count and last verification time.
    Those not yet due for a refresh are yielded with ``requested=False``.

    Newly confirmed 404 retirements are held back until the whole source has
    been fetched. If more than ``not_found_source_ratio`` of the source's slugs
    404ed this run (a provider-wide outage or API change, not isolated board
    closures), none of them is retired: they are downgraded to ordinary
    first-404 cooldown entries and the source is marked incomplete.
    """
    ingest_config = get_config().ingest
    if not_found_source_ratio is None:
        not_found_source_ratio = ingest_config.not_found_source_ratio
    if not_found_source_min_slugs is None:
        not_found_source_min_slugs = ingest_config.not_found_source_min_slugs
    stats = stats or SourceFetchStats(source=source_name.lower(), configured_slugs=len(slugs))
    now_ts = time.time()
    slug_404_cache = load_slug_404_cache()
    source_cache = slug_404_cache.setdefault(source_name.lower(), {})

    active_slugs, retired_slugs, transient_suppressed_count = partition_cooldown_slugs(slugs, source_cache, now_ts)
    log_suppressed_slugs(source_name, stats, transient_suppressed_count, len(retired_slugs))

    for slug in retired_slugs:
        yield retired_board_result(source_name, slug, run_id)

    now = now or datetime.now(timezone.utc)
    skipped_empty_slugs: list[str] = []
    if settled_empty_boards and empty_board_refresh_days > 1:
        to_fetch: list[str] = []
        for slug in active_slugs:
            if slug in settled_empty_boards and not _due_for_refresh(
                source_name, slug, settled_empty_boards[slug], empty_board_refresh_days, now
            ):
                skipped_empty_slugs.append(slug)
            else:
                to_fetch.append(slug)
        if skipped_empty_slugs:
            logger.info(
                "%s: skipping %d settled-empty board(s) (refreshed every %d days)",
                source_name,
                len(skipped_empty_slugs),
                empty_board_refresh_days,
            )
            for slug in skipped_empty_slugs:
                yield BoardFetchResult(source=source_name.lower(), slug=slug, jobs=[], requested=False)
        active_slugs = to_fetch

    skipped_dormant_slugs: list[str] = []
    if settled_dormant_boards and dormant_board_refresh_days > 1:
        to_fetch = []
        for slug in active_slugs:
            if slug in settled_dormant_boards and not _due_for_refresh(
                source_name, slug, settled_dormant_boards[slug][1], dormant_board_refresh_days, now
            ):
                skipped_dormant_slugs.append(slug)
            else:
                to_fetch.append(slug)
        if skipped_dormant_slugs:
            logger.info(
                "%s: skipping %d settled dormant board(s) (refreshed every %d days)",
                source_name,
                len(skipped_dormant_slugs),
                dormant_board_refresh_days,
            )
            for slug in skipped_dormant_slugs:
                job_count = settled_dormant_boards[slug][0]
                stats.jobs_fetched += job_count
                yield BoardFetchResult(
                    source=source_name.lower(),
                    slug=slug,
                    jobs=[],
                    unchanged_job_count=job_count,
                    requested=False,
                )
        active_slugs = to_fetch

    if not active_slugs:
        return

    semaphore = asyncio.Semaphore(max(1, api_fetch_concurrency))
    # Board fetches get their own threads, sized to the semaphore, instead of
    # the event loop's default executor (see ``fetch_one``).
    executor = ThreadPoolExecutor(
        max_workers=max(1, api_fetch_concurrency), thread_name_prefix=f"ingest-{source_name.lower()}"
    )
    cache_lock = asyncio.Lock()
    fetch_errors: list[SlugFetchError] = []

    async def _fetch_one(slug: str) -> tuple[list[JobSchema], SlugFetchError | None]:
        return await fetch_one(
            slug=slug,
            fetch_func=fetch_func,
            semaphore=semaphore,
            source_name=source_name,
            source_404_cache=source_cache,
            cache_lock=cache_lock,
            cooldown_hours=not_found_cooldown_hours,
            run_id=run_id,
            executor=executor,
        )

    fresh_404_count = 0
    deferred_confirmed: list[SlugFetchError] = []

    async def _fetch_window(
        window_slugs: list[str],
    ) -> AsyncGenerator[tuple[str, list[JobSchema], SlugFetchError | None], None]:
        """Fetch ``window_slugs`` in a sliding window, yielding results in completion order.

        Sliding window, not fixed chunks: a fixed chunk waits for its slowest
        board, so one large board (e.g. thousands of SmartRecruiters postings,
        each a detail request) idled every other fetch slot for minutes. Boards
        scheduled plus boards finished but not yet yielded never exceed
        ``chunk_size`` (plus the one board the consumer is ingesting), which
        bounds memory; ``api_fetch_concurrency`` still caps live requests. A
        slot is refilled just before each yield so fetching overlaps the
        consumer's database writes.
        """
        window = max(1, chunk_size)
        slug_order = {slug: index for index, slug in enumerate(window_slugs)}
        pending_slugs = iter(window_slugs)
        in_flight: dict[asyncio.Task[tuple[list[JobSchema], SlugFetchError | None]], str] = {}

        def _refill(held: int) -> None:
            """Schedule slugs until in-flight plus ``held`` unyielded results fill the window."""
            while len(in_flight) + held < window:
                slug = next(pending_slugs, None)
                if slug is None:
                    return
                in_flight[asyncio.create_task(_fetch_one(slug))] = slug

        try:
            _refill(0)
            while in_flight:
                done, _ = await asyncio.wait(in_flight, return_when=asyncio.FIRST_COMPLETED)
                finished = sorted(((in_flight.pop(task), task) for task in done), key=lambda item: slug_order[item[0]])
                for position, (slug, task) in enumerate(finished):
                    _refill(len(finished) - position - 1)
                    source_jobs, error = task.result()
                    yield slug, source_jobs, error
                del finished
        finally:
            # On an error or a closed generator, cancel what hasn't started. A
            # fetch already running in a worker thread can't be interrupted; it
            # finishes (or fails on a closed client) on its own and its result
            # is dropped.
            for task in in_flight:
                task.cancel()
            if in_flight:
                await asyncio.gather(*in_flight, return_exceptions=True)

    def _board_result(slug: str, source_jobs: list[JobSchema], error: SlugFetchError | None) -> BoardFetchResult | None:
        """Record one final fetch outcome; ``None`` for a 404 retirement held back until the end."""
        nonlocal fresh_404_count
        if error is not None:
            fetch_errors.append(error)
            if error.get("status_code") == 404:
                fresh_404_count += 1
            if error.get("error_type") == "http_404_confirmed":
                deferred_confirmed.append(error)
                return None
            stats.record_error(error.get("error_type", "unknown"))
        unchanged_board = unchanged_board_info(source_jobs)
        etag, body_sha256 = response_fingerprint(source_jobs)
        if unchanged_board is not None:
            expected_board_hash, cached_job_count = unchanged_board
            stats.jobs_fetched += cached_job_count
            return BoardFetchResult(
                source=source_name.lower(),
                slug=slug,
                jobs=[],
                error=error,
                unchanged_board_hash=expected_board_hash,
                unchanged_job_count=cached_job_count,
                response_etag=etag,
                response_body_sha256=body_sha256,
            )
        stats.jobs_fetched += len(source_jobs) + len(unchanged_posting_ids(source_jobs))
        return BoardFetchResult(
            source=source_name.lower(),
            slug=slug,
            jobs=source_jobs,
            error=error,
            partial=is_partial(source_jobs),
            unchanged_posting_ids=unchanged_posting_ids(source_jobs),
            failed_posting_ids=failed_posting_ids(source_jobs),
            response_etag=etag,
            response_body_sha256=body_sha256,
        )

    try:
        # Boards that failed with a rate limit or another transient error are not
        # reported yet: they get a second pass once every other board is done, when
        # the provider's rate limit has usually cleared and the client's pacer has
        # slowed down. Without it, a throttled stretch lost those boards for a run
        # (1,625 of 7,924 Greenhouse boards on 2026-12-15).
        second_pass: list[str] = []
        async with aclosing(_fetch_window(active_slugs)) as results:
            async for slug, source_jobs, error in results:
                if error is not None and is_transient_fetch_error(error):
                    second_pass.append(slug)
                    continue
                board = _board_result(slug, source_jobs, error)
                if board is not None:
                    yield board
                del board

        if second_pass and len(second_pass) > len(active_slugs) * SECOND_PASS_MAX_FAILED_RATIO:
            # Nearly everything failed: the provider is down or blocking us, and a
            # second pass at a throttled rate could take hours. Report the failures
            # now; the boards keep their previous snapshots.
            logger.error(
                "%s: %d/%d boards failed with rate limits or transient errors; skipping the second pass",
                source_name,
                len(second_pass),
                len(active_slugs),
            )
            for slug in second_pass:
                board = _board_result(slug, [], _skipped_retry_error(source_name, slug, run_id))
                if board is not None:
                    yield board
            second_pass = []

        if second_pass:
            logger.warning(
                "%s: retrying %d board(s) that failed with rate limits or transient errors",
                source_name,
                len(second_pass),
            )
            recovered = 0
            async with aclosing(_fetch_window(second_pass)) as results:
                async for slug, source_jobs, error in results:
                    recovered += error is None
                    board = _board_result(slug, source_jobs, error)
                    if board is not None:
                        yield board
                    del board
            logger.info("%s: second pass recovered %d/%d board(s)", source_name, recovered, len(second_pass))
    finally:
        # Threads still sleeping in a retry wait finish on their own; don't block on them.
        executor.shutdown(wait=False, cancel_futures=True)

    # Slugs still in first-404 cooldown count as 404s (their expiries are
    # staggered, so a run can see only part of an outage as expired); slugs
    # already confirmed retired or skipped as settled-empty/dormant are excluded from the base.
    considered = len(slugs) - len(retired_slugs) - len(skipped_empty_slugs) - len(skipped_dormant_slugs)
    not_found_total = fresh_404_count + transient_suppressed_count
    source_wide_404 = considered >= not_found_source_min_slugs and not_found_total > considered * not_found_source_ratio
    if source_wide_404 and deferred_confirmed:
        logger.error(
            "%s: %d/%d slugs returned 404 this run; treating source as incomplete "
            "and not retiring any slug. If this repeats every run, the provider is not "
            "down: prune dead slugs from the curated roster or raise "
            "ingest.not_found_source_ratio",
            source_name,
            not_found_total,
            considered,
        )
    for error in deferred_confirmed:
        if source_wide_404:
            # Undo the confirmation so these slugs are rechecked after cooldown.
            slug = error["slug"]
            source_cache[slug] = abs(source_cache.get(slug, error.get("cooldown_until", 0.0)))
            error["error_type"] = "http_404"
        stats.record_error(error["error_type"])
        yield BoardFetchResult(source=source_name.lower(), slug=error["slug"], jobs=[], error=error)

    save_source_404_cache(source_name.lower(), source_cache)

    log_fetch_errors(source_name, fetch_errors, run_id)
