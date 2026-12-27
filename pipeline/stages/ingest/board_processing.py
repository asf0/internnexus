"""Bootstrap/reconciliation dispatch and per-board accounting.

Given a fetched board, decide whether to bootstrap or reconcile it, guard
against suspicious mass drops, and accumulate run totals.
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from pipeline.domain.board_snapshot import build_board_snapshot, with_kept_entries
from pipeline.domain.schemas import JobSchema
from pipeline.domain.sync_result import SourceFetchStats
from pipeline.repositories.board_snapshots import (
    MAX_CARRIES,
    load_settled_board_entries,
    load_snapshot,
    persist_bootstrap_snapshot,
    reconcile_board,
    reconcile_unchanged_board,
)
from pipeline.stages.ingest.response_cache import ResponseCache
from pipeline.stages.cleanup.location.source_fields import normalize_source_location
from pipeline.stages.ingest.source_stream import BoardFetchResult
from pipeline.stages.ingest.sources.rippling import posting_id_from_apply_url as rippling_posting_id
from pipeline.stages.ingest.sources.smartrecruiters import posting_id_from_apply_url as smartrecruiters_posting_id
from pipeline.stages.ingest.upsert import upsert_jobs

logger = logging.getLogger(__name__)


#: Per source, how to read a posting id back from a stored job's apply URL, for
#: sources that skip fetching unchanged postings (see ``ListedJobs``).
_POSTING_ID_FROM_APPLY_URL: dict[str, Callable[[str], str | None]] = {
    "rippling": rippling_posting_id,
    "smartrecruiters": smartrecruiters_posting_id,
}


@dataclass(slots=True)
class IngestTotals:
    total_fetched: int = 0
    total_changed: int = 0
    total_deactivated: int = 0
    boards_fetched: int = 0
    boards_changed: int = 0
    boards_unchanged: int = 0
    boards_fast_path: int = 0
    boards_incomplete: int = 0
    # Of ``boards_fetched``, those for which no request was made this run.
    boards_not_requested: int = 0
    change_reasons: Counter[str] = field(default_factory=Counter)


def with_source_location(job: JobSchema) -> JobSchema:
    """Keep the ATS's structured location, normalized, or clear it for cleanup.

    Fields that :func:`normalize_source_location` rejects are cleared so the
    job is parsed from its free-text location like any other.
    """
    normalized = normalize_source_location(job.city, job.state, job.country)
    city, state, country = normalized if normalized is not None else (None, None, None)
    if (city, state, country) == (job.city, job.state, job.country):
        return job
    return job.model_copy(update={"city": city, "state": state, "country": country})


def is_suspicious_board_drop(
    previous_count: int,
    new_count: int,
    *,
    ratio: float,
    min_count: int,
) -> bool:
    """A board fetch is suspicious if it looks more like a scrape gap than a
    real closure: either it came back fully empty when it previously had
    jobs, or - for boards large enough that turnover noise doesn't dominate -
    it lost more than `ratio` of its previously known jobs in one fetch.
    """
    if previous_count <= 0:
        return False
    if new_count == 0:
        return True
    return previous_count >= min_count and new_count < previous_count * (1 - ratio)


async def _kept_entries(
    db: AsyncSession, board: BoardFetchResult, posting_ids: frozenset[str]
) -> tuple[dict[str, str], set[str]]:
    """Stored manifest entries (fingerprint to hash) for ``posting_ids``, and the ids found.

    Only settled entries count (see ``load_settled_board_entries``). An id
    can be missing because the posting is new (its detail failed before it
    was ever stored) or its stored entry is pending or carried.
    """
    posting_id_for = _POSTING_ID_FROM_APPLY_URL.get(board.source)
    kept: dict[str, str] = {}
    found: set[str] = set()
    if posting_id_for is None:
        return kept, found
    for fingerprint, content_hash, apply_url in await load_settled_board_entries(db, board.source, board.slug):
        posting_id = posting_id_for(apply_url)
        if posting_id is not None and posting_id in posting_ids:
            kept[fingerprint] = content_hash
            found.add(posting_id)
    return kept, found


async def _ingest_bootstrap_board(
    db: AsyncSession,
    board: BoardFetchResult,
    snapshot,
    *,
    sync_id: UUID,
    upsert_batch_size: int,
    totals: IngestTotals,
    verified: bool = True,
) -> None:
    if board.jobs:
        upsert_stats = await upsert_jobs(
            db,
            list(snapshot.jobs_by_fingerprint.values()),
            sync_id=sync_id,
            deduplicate=False,
            batch_size=upsert_batch_size,
        )
        totals.total_changed += upsert_stats.changed
        totals.change_reasons.update(upsert_stats.change_reasons)
    await persist_bootstrap_snapshot(
        db,
        board.source,
        board.slug,
        snapshot,
        verified=verified,
    )
    totals.boards_changed += 1


async def _should_preserve_suspicious_drop(
    db: AsyncSession, board: BoardFetchResult, snapshot, *, ratio: float, min_count: int
) -> bool:
    current = await load_snapshot(db, board.source, board.slug)
    previous_count = current.job_count if current is not None else 0
    if not is_suspicious_board_drop(
        previous_count,
        snapshot.job_count,
        ratio=ratio,
        min_count=min_count,
    ):
        return False
    logger.warning(
        "Suspicious board drop %s/%s (%d -> %d jobs): upserting new/changed postings, deactivating none",
        board.source,
        board.slug,
        previous_count,
        snapshot.job_count,
    )
    return True


async def _reconcile_ingest_board(
    db: AsyncSession,
    board: BoardFetchResult,
    snapshot,
    *,
    confirmed_retired: bool,
    upsert_batch_size: int,
    suspicious_drop_ratio: float,
    suspicious_drop_min_count: int,
    totals: IngestTotals,
    response_cache: ResponseCache | None = None,
) -> None:
    # A suspicious drop (or an empty board) still upserts new and changed
    # postings, but never deactivates: missing postings stay in the snapshot
    # untouched, and the board is not re-verified.
    suspicious = not confirmed_retired and await _should_preserve_suspicious_drop(
        db, board, snapshot, ratio=suspicious_drop_ratio, min_count=suspicious_drop_min_count
    )
    # A partial board (some detail requests failed) is handled the same way but
    # stays verified: the fetch itself worked, so the sweep must not retire the
    # board over one posting whose detail endpoint keeps failing. Its closed
    # postings are deactivated on a later run where every detail succeeds.
    # Suspicious rules win: carried entries are uncounted and the board is unverified.
    preserve_kwargs: dict = {}
    if suspicious:
        preserve_kwargs = {"preserve_missing": True}
    elif board.partial:
        preserve_kwargs = {"preserve_missing": True, "carry_limit": MAX_CARRIES}
    reconcile_stats = await reconcile_board(
        db,
        board.source,
        board.slug,
        snapshot,
        batch_size=upsert_batch_size,
        # A confirmed 404 is drained through the two-strike reconcile, but
        # it is not evidence that the board is alive.
        verified=not confirmed_retired and not suspicious,
        **preserve_kwargs,
    )
    totals.total_changed += reconcile_stats.changed
    totals.change_reasons.update(reconcile_stats.change_reasons)
    totals.total_deactivated += reconcile_stats.deactivated
    if response_cache is not None:
        source_entries = response_cache.setdefault(board.source, {})
        if (
            not confirmed_retired
            and not suspicious
            and not board.partial
            and reconcile_stats.settled
            and board.response_body_sha256 is not None
        ):
            source_entries[board.slug] = {
                "etag": board.response_etag,
                "body_sha256": board.response_body_sha256,
                "board_hash": snapshot.board_hash,
                "job_count": snapshot.job_count,
            }
        else:
            source_entries.pop(board.slug, None)
    if suspicious:
        # Counted only once the reconcile succeeded: a raise is counted by the caller.
        totals.boards_incomplete += 1
        return
    if reconcile_stats.snapshot_changed:
        totals.boards_changed += 1
    else:
        totals.boards_unchanged += 1


async def process_ingest_board(
    db: AsyncSession,
    board: BoardFetchResult,
    *,
    bootstrap: bool,
    sync_id: UUID,
    upsert_batch_size: int,
    suspicious_drop_ratio: float,
    suspicious_drop_min_count: int,
    totals: IngestTotals,
    response_cache: ResponseCache | None = None,
    stats: SourceFetchStats | None = None,
) -> int:
    """Ingest one board and return the number of jobs it contributed."""
    totals.boards_fetched += 1
    confirmed_retired = bool(board.error and board.error.get("error_type") == "http_404_confirmed")
    if board.error is not None and not confirmed_retired:
        totals.boards_incomplete += 1
        return 0

    if not board.requested and board.error is None:
        # Skipped by its refresh cadence. Its stored snapshot stands, but its
        # ``last_verified_at`` must keep ageing: only an answer from the
        # provider is evidence that the board is alive (see ``orphan_sweep``).
        totals.total_fetched += board.unchanged_job_count
        totals.boards_unchanged += 1
        totals.boards_fast_path += 1
        totals.boards_not_requested += 1
        return board.unchanged_job_count

    if board.unchanged_board_hash is not None and not bootstrap:
        matched, job_count = await reconcile_unchanged_board(
            db, board.source, board.slug, board.unchanged_board_hash
        )
        if matched:
            totals.total_fetched += job_count
            totals.boards_unchanged += 1
            totals.boards_fast_path += 1
            if response_cache is not None and board.response_body_sha256 is not None:
                response_cache.setdefault(board.source, {})[board.slug] = {
                    "etag": board.response_etag,
                    "body_sha256": board.response_body_sha256,
                    "board_hash": board.unchanged_board_hash,
                    "job_count": job_count,
                }
            return job_count
        if response_cache is not None:
            response_cache.get(board.source, {}).pop(board.slug, None)
        logger.warning(
            "Response cache mismatch for %s/%s; skipping fast path so next run re-fetches in full",
            board.source,
            board.slug,
        )
        totals.boards_incomplete += 1
        if stats is not None:
            stats.jobs_fetched = max(0, stats.jobs_fetched - board.unchanged_job_count)
            stats.record_error("response_cache_mismatch")
        return 0

    if board.partial and bootstrap:
        # No previous snapshot to merge into: treat it like a failed fetch.
        logger.warning("Skipping partial bootstrap board %s/%s (detail requests failed)", board.source, board.slug)
        totals.boards_incomplete += 1
        return 0

    # Postings listed without a fresh detail (skipped as unchanged, or whose
    # detail request failed) keep their stored entries: they are still on the
    # board, so only postings gone from the listing are struck. The board is
    # partial (nothing struck beyond the counted carry) only while some of them
    # have no stored entry to keep.
    kept: dict[str, str] = {}
    without_detail = board.unchanged_posting_ids | board.failed_posting_ids
    if without_detail:
        kept, found = await _kept_entries(db, board, without_detail)
        missing_unchanged = board.unchanged_posting_ids - found
        if missing_unchanged:
            logger.warning(
                "%s/%s: %d unchanged posting(s) have no stored entry; treating the board as partial",
                board.source,
                board.slug,
                len(missing_unchanged),
            )
        partial = bool(missing_unchanged or (board.failed_posting_ids - found)) or (
            board.partial and not board.failed_posting_ids
        )
        board = replace(board, partial=partial)
        if partial and bootstrap:
            totals.boards_incomplete += 1
            return 0

    snapshot = with_kept_entries(build_board_snapshot(with_source_location(job) for job in board.jobs), kept)
    listed = len(board.jobs) + len(kept)
    totals.total_fetched += listed

    if bootstrap:
        await _ingest_bootstrap_board(
            db,
            board,
            snapshot,
            sync_id=sync_id,
            upsert_batch_size=upsert_batch_size,
            totals=totals,
            verified=not confirmed_retired,
        )
    else:
        await _reconcile_ingest_board(
            db,
            board,
            snapshot,
            confirmed_retired=confirmed_retired,
            upsert_batch_size=upsert_batch_size,
            suspicious_drop_ratio=suspicious_drop_ratio,
            suspicious_drop_min_count=suspicious_drop_min_count,
            totals=totals,
            response_cache=response_cache,
        )
    if not board.requested:
        # Counted last: a board that raises above stays in the attempted ones,
        # like every other board in ``boards_incomplete``.
        totals.boards_not_requested += 1
    return listed
