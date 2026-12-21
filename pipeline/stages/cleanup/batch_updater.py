"""Batch processing with database for cleanup module."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from pipeline.stages.cleanup.exporter import _process_test_mode_chunked
from pipeline.stages.cleanup.loop import CleanupRecord, run_cleanup_loop
from pipeline.stages.cleanup.normalizer import _normalize_existing_states
from pipeline.stages.cleanup.location_parser import _parse_location_only
from pipeline.repositories import LocationUpdate
from pipeline.repositories.filter_fields_fill import fill_filter_fields
from pipeline.infra.db import AsyncSessionLocal
from pipeline.repositories.sqlalchemy_repo import SQLAlchemyJobRepository
from pipeline.infra.lru import LRUDict

logger = logging.getLogger(__name__)


async def _apply_batch_updates(repo: SQLAlchemyJobRepository, updates: list[dict]) -> None:
    if not updates:
        return

    location_updates = [
        LocationUpdate(
            job_id=update["id"],
            city=update["city"],
            state=update["state"],
            country=update["country"],
            is_remote=False,
            expected_location=update.get("location"),
        )
        for update in updates
    ]
    await repo.update_job_locations(location_updates)


async def _process_production_mode_chunked(
    session: AsyncSession,
    since,
    process_all,
    limit: int | None,
    parse_concurrency: int = 12,
    chunk_size: int = 5000,
    location_cache_max_size: int = 10_000,
    warm_batch: int = 500,
) -> int:
    repo = SQLAlchemyJobRepository(session)
    location_cache: LRUDict[str, dict] = LRUDict(max_size=location_cache_max_size)

    logger.info("Building unique location cache and applying changes...")

    async def _warm(locations: list[str]) -> None:
        if not locations:
            return
        semaphore = asyncio.Semaphore(max(1, parse_concurrency))

        async def _parse_one(location: str) -> tuple[str, dict]:
            async with semaphore:
                return location, _parse_location_only(location)

        for i in range(0, len(locations), warm_batch):
            batch = locations[i : i + warm_batch]
            parsed_pairs = await asyncio.gather(*[_parse_one(loc) for loc in batch])
            for loc, parsed in parsed_pairs:
                location_cache[loc] = parsed

    async def emit(records: list[CleanupRecord]) -> int:
        changed = [r for r in records if r.changed]
        updates = [
            {
                "id": r.job_id,
                "city": r.city,
                "state": r.state,
                "country": r.country,
                "location": r.original_location,
            }
            for r in changed
        ]
        if updates:
            await _apply_batch_updates(repo, updates)
        return len(changed)

    stats = await run_cleanup_loop(
        repo=repo,
        since=since,
        process_all=process_all,
        chunk_size=chunk_size,
        location_cache=location_cache,
        emit=emit,
        prepare_unknown=_warm,
        after_batch=session.expunge_all,
        limit=limit,
    )
    logger.info(f"Normalized {stats.unique_locations} unique locations")
    logger.info(f"Processed {stats.processed} jobs, updated {stats.emitted}")
    return stats.emitted


async def cleanup_locations(
    session: AsyncSession | None = None,
    since: datetime | None = None,
    process_all: bool = False,
    test_mode: bool = False,
    limit: int | None = None,
    parse_concurrency: int = 12,
    chunk_size: int = 5000,
    location_cache_max_size: int = 10_000,
    warm_batch: int = 500,
    normalize_since: datetime | None = None,
) -> int:
    logger.info("=" * 60)
    logger.info("STEP 3: Cleaning up locations...")
    logger.info("=" * 60)

    if test_mode:
        logger.info("TEST MODE: Writing results to CSV (no database changes)")

    should_close_session = session is None
    active_session = session if session is not None else AsyncSessionLocal()

    try:
        # The raw normalization UPDATEs otherwise scan every job row; scope
        # them to rows seen since the last completed run unless the caller
        # explicitly asked for a full pass (since/process_all semantics for
        # the parse loop below are unchanged).
        raw_update_since = since if since is not None else normalize_since
        if process_all:
            raw_update_since = since
        states_fixed = await _normalize_existing_states(active_session, since=raw_update_since)
        if states_fixed > 0:
            logger.info(f"Fixed {states_fixed} states that were actually countries")

        if since:
            logger.info(f"Processing jobs updated since {since}")
        elif process_all:
            logger.info("Processing ALL active jobs with locations")
        else:
            logger.info("Processing jobs that have not been normalized yet")

        if test_mode:
            return await _process_test_mode_chunked(
                active_session,
                since,
                process_all,
                limit,
                chunk_size=chunk_size,
                location_cache_max_size=location_cache_max_size,
            )

        # Same scope as the raw normalization above. Ingest derives these fields
        # for every row it writes, so only rows from before that need filling.
        filled = await fill_filter_fields(active_session, since=raw_update_since, batch_size=chunk_size, limit=limit)
        if filled:
            logger.info(f"Filled job type or work mode from the title or location of {filled} jobs")

        return await _process_production_mode_chunked(
            active_session,
            since,
            process_all,
            limit,
            parse_concurrency=parse_concurrency,
            chunk_size=chunk_size,
            location_cache_max_size=location_cache_max_size,
            warm_batch=warm_batch,
        )
    finally:
        if should_close_session:
            await active_session.close()
