"""Streamed ingestion orchestration.

Sequences the ATS sources, fetches each concurrently (``source_stream``),
processes boards (``board_processing``), and assembles the run result. The
slug-404 cooldown cache lives in ``slug_cooldown``.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncGenerator
from contextlib import aclosing
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from pipeline.domain.sync_result import IngestResult, SourceFetchStats
from pipeline.repositories.board_snapshots import (
    is_bootstrap_complete,
    iter_settled_member_jobs,
    load_settled_board_hashes,
    load_settled_dormant_boards,
    load_settled_empty_boards,
)
from pipeline.repositories.sync_ops import (
    SYNC_BATCH_SIZE,
    batched_mark_stale_jobs_inactive,
)
from pipeline.stages.ingest.board_processing import IngestTotals, process_ingest_board
from pipeline.stages.ingest.response_cache import (
    ResponseCache,
    filter_verified_cache,
    load_response_cache,
    save_response_cache,
)
from pipeline.stages.ingest.source_stream import BoardFetchResult, fetch_source_jobs_streamed
from pipeline.stages.ingest.sources.registry import (
    get_ashby_slugs,
    get_greenhouse_slugs,
    get_lever_eu_slugs,
    get_lever_slugs,
    get_roster_slugs,
)
from pipeline.stages.ingest.sources.greenhouse import GreenhouseClient
from pipeline.stages.ingest.sources.lever import LeverClient
from pipeline.stages.ingest.sources.ashby import AshbyClient
from pipeline.stages.ingest.sources.recruitee import RecruiteeClient
from pipeline.stages.ingest.sources.rippling import (
    RipplingClient,
    posting_id_from_apply_url as rippling_posting_id_from_apply_url,
    posting_signature as rippling_posting_signature,
)
from pipeline.stages.ingest.sources.smartrecruiters import (
    SmartRecruitersClient,
    posting_id_from_apply_url,
    posting_signature,
)
from pipeline.stages.ingest.sources.workable import WorkableClient
from pipeline.stages.ingest.sources.protocols import JobSourceClient
from pipeline.infra.pipeline_config import get_config

logger = logging.getLogger(__name__)


def _close_api_clients(*clients: JobSourceClient) -> None:
    """Best-effort close for ATS clients."""
    for client in clients:
        close = getattr(client, "close", None)
        if callable(close):
            try:
                close()
            except Exception as exc:  # noqa: BLE001  # client close is best-effort
                logger.warning("Failed to close %s client: %s", client.__class__.__name__, exc)


@dataclass(frozen=True, slots=True)
class _SourceDone:
    source_name: str


@dataclass(frozen=True, slots=True)
class _SourceFailed:
    source_name: str
    error: Exception


_QueueItem = tuple[str, BoardFetchResult] | _SourceDone | _SourceFailed


async def _pump(source_name: str, stream: AsyncGenerator[BoardFetchResult, None], queue: asyncio.Queue[_QueueItem]) -> None:
    """Feed one source's boards into the shared ingest queue, then a done (or failed) marker.

    The bounded queue applies back-pressure: a source whose boards wait to be
    ingested stops fetching more, so memory stays bounded by each source's
    window (``ingest.slug_chunk_size``) plus the queue.
    """
    try:
        # aclosing: on cancellation, cancel this source's pending fetches.
        async with aclosing(stream) as boards:
            async for board in boards:
                await queue.put((source_name, board))
    except Exception as exc:  # noqa: BLE001  # handed to the consumer, which re-raises it (CancelledError is not an Exception)
        await queue.put(_SourceFailed(source_name, exc))
        return
    await queue.put(_SourceDone(source_name))


async def _skip_unchanged_smartrecruiters_postings(
    db: AsyncSession, client: SmartRecruitersClient, *, refresh_days: int
) -> None:
    """Give the client the stored postings it need not fetch again (see ``smartrecruiters``).

    Best-effort: if the stored postings can't be read, every posting is fetched.
    """
    if refresh_days <= 1:
        return
    signatures: set[int] = set()
    try:
        async for slug, apply_url, posted_at, title in iter_settled_member_jobs(db, "smartrecruiters"):
            posting_id = posting_id_from_apply_url(apply_url)
            if posting_id is not None:
                signatures.add(posting_signature(slug, posting_id, posted_at, title))
        # End the read transaction instead of holding it open through the fetch.
        await db.commit()
    except Exception:  # noqa: BLE001  # an optimization must not fail ingest
        logger.exception("SmartRecruiters: could not load stored postings; fetching every posting in full")
        await db.rollback()
        return
    client.set_known_postings(signatures, refresh_days=refresh_days)
    logger.info(
        "SmartRecruiters: %d stored posting(s) are fetched again only if changed or due for their %d-day refresh",
        len(signatures),
        refresh_days,
    )


async def _skip_unchanged_rippling_postings(
    db: AsyncSession, client: RipplingClient, *, refresh_days: int
) -> None:
    """Give the Rippling client the stored postings it need not hydrate again."""
    if refresh_days <= 1:
        return
    signatures: set[int] = set()
    try:
        async for slug, apply_url, _posted_at, title in iter_settled_member_jobs(db, "rippling"):
            posting_id = rippling_posting_id_from_apply_url(apply_url)
            if posting_id is not None:
                signatures.add(rippling_posting_signature(slug, posting_id, title))
        await db.commit()
    except Exception:  # noqa: BLE001  # an optimization must not fail ingest
        logger.exception("Rippling: could not load stored postings; fetching every posting in full")
        await db.rollback()
        return
    client.set_known_postings(signatures, refresh_days=refresh_days)
    logger.info(
        "Rippling: %d stored posting(s) are fetched again only if changed or due for their %d-day refresh",
        len(signatures),
        refresh_days,
    )


_SINGLE_REQUEST_SOURCES = ("greenhouse", "lever", "ashby", "recruitee", "workable")


async def _prepare_response_cache(
    db: AsyncSession,
    clients: dict[str, JobSourceClient],
) -> ResponseCache:
    """Load persisted ETag/body-hash cache, filter against settled DB boards, and arm clients."""
    raw_cache = load_response_cache()
    verified: ResponseCache = {}
    if raw_cache:
        try:
            settled_hashes = await load_settled_board_hashes(db, _SINGLE_REQUEST_SOURCES)
            await db.commit()
            verified = filter_verified_cache(raw_cache, settled_hashes)
        except Exception:  # noqa: BLE001  # cache is an optimization; never fail ingest
            logger.exception("Could not load settled board hashes; starting with an empty response cache")
            if hasattr(db, "rollback"):
                await db.rollback()

    armed = sum(len(entries) for entries in verified.values())
    for source_key, client in clients.items():
        enable = getattr(client, "enable_response_cache", None)
        if callable(enable):
            # Pass a shallow copy per source so worker threads only read while
            # the DB consumer mutates ``verified`` on the event loop thread.
            enable(dict(verified.get(source_key, {})))
    logger.info("Armed HTTP 304 / raw-body fast path for %d verified settled board(s)", armed)
    return verified


async def _load_settled_empty_boards_by_source(
    db: AsyncSession,
    sources: tuple[str, ...],
    *,
    refresh_days: int,
) -> dict[str, dict[str, datetime | None]]:
    """Load settled empty boards grouped by source for periodic refresh skipping."""
    if refresh_days <= 1 or not sources:
        return {}
    try:
        rows = await load_settled_empty_boards(db, sources)
        await db.commit()
    except Exception:  # noqa: BLE001  # optimization must never fail ingest
        logger.exception("Could not load settled empty boards; fetching all empty boards")
        if hasattr(db, "rollback"):
            await db.rollback()
        return {}
    grouped: dict[str, dict[str, datetime | None]] = {}
    for (source_key, slug), last_verified_at in rows.items():
        grouped.setdefault(source_key, {})[slug] = last_verified_at
    logger.info(
        "Loaded %d settled-empty board(s) for %d-day refresh cadence",
        len(rows),
        refresh_days,
    )
    return grouped


async def _load_settled_dormant_boards_by_source(
    db: AsyncSession,
    refresh_days_by_source: dict[str, int],
    *,
    active_window_days: int,
) -> dict[str, dict[str, tuple[int, datetime | None]]]:
    """Load settled dormant non-empty boards for sources configured with a multi-day refresh cadence."""
    target_sources = tuple(source for source, days in refresh_days_by_source.items() if days > 1)
    if not target_sources:
        return {}
    try:
        rows = await load_settled_dormant_boards(db, target_sources, active_window_days=active_window_days)
        await db.commit()
    except Exception:  # noqa: BLE001  # optimization must never fail ingest
        logger.exception("Could not load settled dormant boards; fetching all non-empty boards")
        if hasattr(db, "rollback"):
            await db.rollback()
        return {}
    grouped: dict[str, dict[str, tuple[int, datetime | None]]] = {}
    for (source_key, slug), info in rows.items():
        grouped.setdefault(source_key, {})[slug] = info
    logger.info(
        "Loaded %d settled dormant board(s) across %s (active window=%dd)",
        len(rows),
        ", ".join(f"{src}:{refresh_days_by_source[src]}d" for src in target_sources),
        active_window_days,
    )
    return grouped


async def fetch_and_ingest_streamed(
    db: AsyncSession,
    *,
    chunk_size: int,
    upsert_batch_size: int,
    api_fetch_concurrency: int,
    not_found_cooldown_hours: int,
    sync_id: UUID,
) -> IngestResult:
    """Fetch and reconcile company boards with zero writes when unchanged."""
    ingest_config = get_config().ingest
    board_refresh_days = ingest_config.board_refresh_days_by_source
    gh_slugs = get_greenhouse_slugs()
    lever_eu_slugs = get_lever_eu_slugs()
    # EU boards share the "lever" source; the client routes them to the EU API.
    lever_slugs = get_lever_slugs() + lever_eu_slugs
    ashby_slugs = get_ashby_slugs()
    recruitee_slugs = get_roster_slugs("recruitee")
    workable_slugs = get_roster_slugs("workable")
    rippling_slugs = get_roster_slugs("rippling")
    smartrecruiters_slugs = get_roster_slugs("smartrecruiters")

    logger.info(
        "Fetching %d Greenhouse, %d Lever (%d EU), %d Ashby, %d Recruitee, %d Workable, "
        "%d Rippling, %d SmartRecruiters companies, up to %d slugs in flight per source...",
        len(gh_slugs),
        len(lever_slugs),
        len(lever_eu_slugs),
        len(ashby_slugs),
        len(recruitee_slugs),
        len(workable_slugs),
        len(rippling_slugs),
        len(smartrecruiters_slugs),
        chunk_size,
    )

    greenhouse: JobSourceClient = GreenhouseClient()
    lever: JobSourceClient = LeverClient(eu_slugs=lever_eu_slugs)
    ashby: JobSourceClient = AshbyClient()
    recruitee: JobSourceClient = RecruiteeClient()
    workable: JobSourceClient = WorkableClient()
    rippling_client = RipplingClient()
    rippling: JobSourceClient = rippling_client
    smartrecruiters_client = SmartRecruitersClient()
    smartrecruiters: JobSourceClient = smartrecruiters_client

    totals = IngestTotals()
    bootstrap = False
    source_stats: dict[str, SourceFetchStats] = {}
    failed_boards: list[str] = []
    sources: tuple[tuple[str, list[str], JobSourceClient], ...] = (
        ("Greenhouse", gh_slugs, greenhouse),
        ("Lever", lever_slugs, lever),
        ("Ashby", ashby_slugs, ashby),
        ("Recruitee", recruitee_slugs, recruitee),
        ("Workable", workable_slugs, workable),
        ("Rippling", rippling_slugs, rippling),
        ("SmartRecruiters", smartrecruiters_slugs, smartrecruiters),
    )
    # Every source is fetched at once: each is a different provider with its
    # own rate limits, so ingest takes about as long as the slowest source
    # instead of the sum of all of them (about 2h10m for the six besides
    # SmartRecruiters on 2026-12-15). Boards are still ingested one at a time,
    # on this one session, in the order they arrive; a deeper queue keeps all
    # seven fetchers running while a large changed board upserts to Postgres.
    queue: asyncio.Queue[_QueueItem] = asyncio.Queue(maxsize=max(32, len(sources) * 4))
    pumps: list[asyncio.Task[None]] = []
    source_totals: dict[str, int] = {}
    board_counts: dict[str, int] = {}
    source_timings: dict[str, float] = {}
    response_cache: ResponseCache | None = None
    settled_empty_by_source: dict[str, dict[str, datetime | None]] = {}
    settled_dormant_by_source: dict[str, dict[str, tuple[int, datetime | None]]] = {}
    single_request_clients: dict[str, JobSourceClient] = {
        "greenhouse": greenhouse,
        "lever": lever,
        "ashby": ashby,
        "recruitee": recruitee,
        "workable": workable,
    }
    try:
        bootstrap = not await is_bootstrap_complete(db)
        # End the read transaction instead of holding it open through HTTP fetches.
        if hasattr(db, "commit"):
            await db.commit()
        # Before any fetch starts: priming reads the session the boards are
        # then ingested on. Not during the bootstrap: it upserts (and so
        # sights) only fetched jobs, and its global mark-stale would deactivate
        # skipped postings.
        if smartrecruiters_slugs and not bootstrap:
            await _skip_unchanged_smartrecruiters_postings(
                db, smartrecruiters_client, refresh_days=ingest_config.smartrecruiters_refresh_days
            )
        if rippling_slugs and not bootstrap:
            await _skip_unchanged_rippling_postings(
                db, rippling_client, refresh_days=ingest_config.rippling_refresh_days
            )
        if not bootstrap:
            response_cache = await _prepare_response_cache(db, single_request_clients)
            active_sources = tuple(name.lower() for name, slugs, _ in sources if slugs)
            settled_empty_by_source = await _load_settled_empty_boards_by_source(
                db, active_sources, refresh_days=ingest_config.empty_board_refresh_days
            )
            settled_dormant_by_source = await _load_settled_dormant_boards_by_source(
                db,
                {source: days for source, days in board_refresh_days.items() if source in active_sources},
                active_window_days=ingest_config.source_board_active_window_days,
            )
        ingest_start = time.monotonic()
        for source_name, slugs, client in sources:
            source_key = source_name.lower()
            source_stats[source_key] = SourceFetchStats(source=source_key, configured_slugs=len(slugs))
            source_totals[source_name] = 0
            board_counts[source_name] = 0
            source_refresh_days = 0 if bootstrap else board_refresh_days.get(source_key, 0)
            stream = fetch_source_jobs_streamed(
                source_name=source_name,
                slugs=slugs,
                fetch_func=client.fetch_jobs,
                chunk_size=chunk_size,
                api_fetch_concurrency=api_fetch_concurrency,
                not_found_cooldown_hours=not_found_cooldown_hours,
                run_id=str(sync_id),
                stats=source_stats[source_key],
                settled_empty_boards=settled_empty_by_source.get(source_key),
                empty_board_refresh_days=0 if bootstrap else ingest_config.empty_board_refresh_days,
                settled_dormant_boards=settled_dormant_by_source.get(source_key),
                dormant_board_refresh_days=source_refresh_days,
            )
            pumps.append(asyncio.create_task(_pump(source_name, stream, queue), name=f"ingest-{source_key}"))

        remaining = len(pumps)
        while remaining:
            item = await queue.get()
            if isinstance(item, _SourceFailed):
                raise item.error
            if isinstance(item, _SourceDone):
                remaining -= 1
                elapsed = round(time.monotonic() - ingest_start, 1)
                source_timings[item.source_name.lower()] = elapsed
                if item.source_name == "SmartRecruiters":
                    smartrecruiters_client.clear_known_postings()
                elif item.source_name == "Rippling":
                    rippling_client.clear_known_postings()
                logger.info(
                    "Fetched %d %s jobs from %d board(s) in %.1fs",
                    source_totals[item.source_name],
                    item.source_name,
                    board_counts[item.source_name],
                    elapsed,
                )
                continue
            source_name, board = item
            stats = source_stats[source_name.lower()]
            board_counts[source_name] += 1
            if bootstrap and (board.partial or board.unchanged_posting_ids):
                # Skipped by process_ingest_board: its jobs have no
                # snapshot, so the source must not count as complete.
                stats.record_error("partial_board")
            try:
                source_totals[source_name] += await process_ingest_board(
                    db,
                    board,
                    bootstrap=bootstrap,
                    sync_id=sync_id,
                    upsert_batch_size=upsert_batch_size,
                    suspicious_drop_ratio=ingest_config.suspicious_drop_ratio,
                    suspicious_drop_min_count=ingest_config.suspicious_drop_min_count,
                    totals=totals,
                    response_cache=response_cache,
                    stats=stats,
                )
            except Exception:  # noqa: BLE001  # one bad board must not end the run (CancelledError is not an Exception)
                # Treated like a failed fetch: the board keeps its previous
                # snapshot, so nothing on it is deactivated, and the
                # source is reported incomplete.
                logger.exception(
                    "Failed to ingest board %s/%s; keeping its previous snapshot", board.source, board.slug
                )
                await db.rollback()
                totals.boards_incomplete += 1
                failed_boards.append(f"{board.source}/{board.slug}")
                stats.record_error("board_processing_error")
            del board, item
    finally:
        # On an error, cancel every source's pending fetches now, before the
        # clients they use are closed.
        for pump in pumps:
            pump.cancel()
        if pumps:
            await asyncio.gather(*pumps, return_exceptions=True)
        smartrecruiters_client.clear_known_postings()
        rippling_client.clear_known_postings()
        for client in single_request_clients.values():
            clear = getattr(client, "clear_response_cache", None)
            if callable(clear):
                clear()
        if response_cache is not None:
            save_response_cache(response_cache)
        _close_api_clients(greenhouse, lever, ashby, recruitee, workable, rippling, smartrecruiters)

    if failed_boards:
        # Such a board keeps its old snapshot and ages towards retirement if it
        # fails every run, so make it visible.
        logger.warning(
            "%d board(s) failed processing and kept their previous snapshots: %s%s",
            len(failed_boards),
            ", ".join(failed_boards[:20]),
            " ..." if len(failed_boards) > 20 else "",
        )
    logger.info(
        "Streamed ingestion complete: %d jobs processed, %d inserted/changed/reactivated "
        "(%d board(s) took unchanged fast path; by reason: %s)",
        totals.total_fetched,
        totals.total_changed,
        totals.boards_fast_path,
        dict(totals.change_reasons.most_common()),
    )
    return IngestResult(
        sync_id=sync_id,
        total_fetched=totals.total_fetched,
        source_counts={source: stats.jobs_fetched for source, stats in source_stats.items()},
        fetch_error_counts={source: stats.fetch_errors for source, stats in source_stats.items()},
        source_complete={source: stats.complete for source, stats in source_stats.items()},
        jobs_changed=totals.total_changed,
        jobs_deactivated=totals.total_deactivated,
        snapshot_mode=not bootstrap,
        snapshot_bootstrap=bootstrap,
        boards_fetched=totals.boards_fetched,
        boards_changed=totals.boards_changed,
        boards_unchanged=totals.boards_unchanged,
        boards_incomplete=totals.boards_incomplete,
        boards_failed=len(failed_boards),
        boards_not_requested=totals.boards_not_requested,
        change_reasons=dict(totals.change_reasons),
        configured_sources=tuple(source for source, stats in source_stats.items() if stats.configured_slugs > 0),
        source_timings=source_timings,
    )


async def mark_stale_jobs_inactive(
    session: AsyncSession,
    sync_id: UUID,
    batch_size: int | None = None,
    max_attempts: int | None = None,
    base_delay: float | None = None,
    max_delay: float | None = None,
) -> int:
    """Mark active non-manual jobs that were not seen this run as inactive.

    Uses the run-scoped sightings table to identify jobs not observed this run.

    Args:
        session: SQLAlchemy async session.
        sync_id: Synchronization run whose sightings define active jobs.
        batch_size: Number of rows per batch. Defaults to SYNC_BATCH_SIZE.
        max_attempts: Maximum retry attempts. Defaults to 3.
        base_delay: Base delay in seconds. Defaults to 0.5.
        max_delay: Maximum delay in seconds. Defaults to 4.0.

    Returns:
        Number of jobs marked inactive.
    """
    if batch_size is None:
        batch_size = SYNC_BATCH_SIZE
    return await batched_mark_stale_jobs_inactive(
        session,
        sync_id,
        batch_size=batch_size,
        max_attempts=max_attempts,
        base_delay=base_delay,
        max_delay=max_delay,
    )
