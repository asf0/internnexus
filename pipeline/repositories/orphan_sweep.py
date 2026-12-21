"""Retire stale ATS boards and deactivate jobs that no live board lists.

Snapshot reconciliation only ever looks at boards it fetched, so two kinds of
job would otherwise stay active forever:

* jobs on a board that stopped verifying (dead slug, persistent errors, or
  removed from the roster), and
* jobs that were never on any snapshotted board at all (legacy rows from the
  old discovery roster).

The sweep handles both with one rule. First, stale boards have their snapshot
rows deleted. A board is stale when its ``last_verified_at`` is older than
``board_stale_days`` *and* older than the start of the ``board_stale_runs``-th
most recent completed run, i.e. it also missed that many runs. Runs are
manual, so wall-clock age alone would retire every board that merely fails
the first run after a long gap; with fewer completed runs on record nothing
is stale. A settled board of a source with a refresh cadence
(``ingest.source_board_refresh_days``) is not requested on every run, and the
time it was skipped is not time it was failing: both limits are moved back by
its source's cadence, so they start once the board was due. Then
every active, non-manual job that no remaining board lists in
``job_board_memberships`` is deactivated. Pending members still count, so a
job on its first miss stays active until reconciliation's second strike.

A job that reappears is reactivated by the normal upsert: its board snapshot
either is new or no longer lists it, so it is treated as changed.

Guard: if the sweep would deactivate more than ``max_ratio`` of the active,
non-manual jobs, nothing is written unless ``allow_large`` is set. That keeps
an outage or a roster mistake from emptying the site, and makes the one-time
cleanup of the legacy backlog an explicit operator decision.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from pipeline.infra.job_cache import invalidate_job_detail_cache
from pipeline.repositories.db_retry import with_db_retry

logger = logging.getLogger(__name__)



def _verified_since_cutoff(snapshots: str) -> str:
    """SQL: the board row is not stale. ``:refresh_days`` is a JSON object of source to cadence in days."""
    return (
        f"{snapshots}.last_verified_at >= CAST(:cutoff AS timestamptz) - make_interval("
        f"days => COALESCE((CAST(:refresh_days AS jsonb) ->> {snapshots}.source::text)::int, 0))"
    )


_ORPHAN_PREDICATE = f"""
    jobs.is_active IS TRUE
    AND jobs.source <> 'manual'::job_source
    AND NOT EXISTS (
        SELECT 1
        FROM job_board_memberships m
        JOIN job_board_snapshots s ON s.source = m.source AND s.company_slug = m.company_slug
        WHERE m.fingerprint = jobs.fingerprint
          AND {_verified_since_cutoff("s")}
    )
"""

_COUNT_SQL = f"""
    SELECT
        (SELECT count(*) FROM jobs WHERE jobs.is_active IS TRUE AND jobs.source <> 'manual'::job_source) AS active,
        (SELECT count(*) FROM jobs WHERE {_ORPHAN_PREDICATE}) AS orphans,
        (SELECT count(*) FROM job_board_snapshots b WHERE NOT ({_verified_since_cutoff("b")})) AS stale_boards
"""

_BREAKDOWN_BY_SOURCE_SQL = f"""
    SELECT jobs.source::text AS source, count(*) AS n
    FROM jobs WHERE {_ORPHAN_PREDICATE}
    GROUP BY 1 ORDER BY 2 DESC
"""

_TOP_COMPANIES_SQL = f"""
    SELECT jobs.source::text AS source, jobs.company AS company, count(*) AS n
    FROM jobs WHERE {_ORPHAN_PREDICATE}
    GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 20
"""

_NTH_COMPLETED_RUN_SQL = """
    SELECT started_at FROM pipeline_runs
    WHERE status = 'completed'
    ORDER BY started_at DESC
    OFFSET :offset LIMIT 1
"""

# No board is older than this: used when too few runs are on record.
_NOTHING_IS_STALE = datetime(1970, 1, 1, tzinfo=timezone.utc)

# Their job_board_memberships rows go with them (ON DELETE CASCADE).
_DELETE_STALE_BOARDS_SQL = f"""
    DELETE FROM job_board_snapshots b WHERE NOT ({_verified_since_cutoff("b")})
"""

_ORPHAN_IDS_SQL = f"""
    SELECT jobs.id FROM jobs
    WHERE {_ORPHAN_PREDICATE}
    ORDER BY jobs.id
    LIMIT :n
"""

# The ids are listed once, then updated in batches. Memberships cannot change
# in between: the
# sweep runs inside the job sync lock, which ingest also holds. The guards
# keep a job that was deactivated or turned manual meanwhile out of the count.
_DEACTIVATE_IDS_SQL = """
    UPDATE jobs SET is_active = false
    WHERE jobs.id = ANY(:ids)
      AND jobs.is_active IS TRUE
      AND jobs.source <> 'manual'::job_source
    RETURNING jobs.id
"""


@dataclass(frozen=True)
class SweepResult:
    active_jobs: int = 0
    orphans_found: int = 0
    stale_boards: int = 0
    boards_retired: int = 0
    jobs_deactivated: int = 0
    skipped_reason: str | None = None
    orphans_by_source: dict[str, int] = field(default_factory=dict)

    def to_metadata(self) -> dict[str, object]:
        return {
            "sweep_active_jobs": self.active_jobs,
            "sweep_orphans_found": self.orphans_found,
            "sweep_orphans_by_source": dict(self.orphans_by_source),
            "sweep_stale_boards": self.stale_boards,
            "boards_retired": self.boards_retired,
            "orphans_swept": self.jobs_deactivated,
            "sweep_skipped_reason": self.skipped_reason,
        }


async def stale_board_cutoff(
    session: AsyncSession,
    *,
    board_stale_days: int,
    board_stale_runs: int,
    now: datetime | None = None,
) -> datetime:
    """Boards last verified before this instant, less their source's cadence, are stale (see module docstring)."""
    age_cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=board_stale_days)
    nth_run_started = await session.scalar(text(_NTH_COMPLETED_RUN_SQL), {"offset": board_stale_runs - 1})
    if nth_run_started is None:
        return _NOTHING_IS_STALE
    return min(age_cutoff, nth_run_started)


async def sweep_orphaned_jobs(
    session: AsyncSession,
    *,
    board_stale_days: int,
    board_stale_runs: int,
    max_ratio: float,
    board_refresh_days: Mapping[str, int] | None = None,
    allow_large: bool = False,
    dry_run: bool = False,
    batch_size: int = 5000,
    now: datetime | None = None,
    max_attempts: int | None = None,
    base_delay: float | None = None,
    max_delay: float | None = None,
) -> SweepResult:
    """Retire stale boards, then deactivate jobs listed by no live board."""
    cutoff = await stale_board_cutoff(
        session, board_stale_days=board_stale_days, board_stale_runs=board_stale_runs, now=now
    )
    params = {"cutoff": cutoff, "refresh_days": json.dumps(dict(board_refresh_days or {}))}

    counts = (await session.execute(text(_COUNT_SQL), params)).one()
    active, orphans, stale_boards = int(counts.active), int(counts.orphans), int(counts.stale_boards)
    by_source: dict[str, int] = {}
    if orphans:
        by_source = {row.source: int(row.n) for row in await session.execute(text(_BREAKDOWN_BY_SOURCE_SQL), params)}
    await session.rollback()  # end the read transaction; no locks held across the decision
    found = {
        "active_jobs": active,
        "orphans_found": orphans,
        "stale_boards": stale_boards,
        "orphans_by_source": by_source,
    }
    logger.info(
        "Orphan sweep: %d of %d active jobs are on no live board %s; %d stale board(s) (cutoff %s, less each source's refresh cadence)",
        orphans,
        active,
        by_source,
        stale_boards,
        cutoff.isoformat(),
    )

    if orphans == 0 and stale_boards == 0:
        return SweepResult(**found)

    limit = int(active * max_ratio)
    if orphans > limit and not allow_large:
        await _log_top_companies(session, params)
        reason = (
            f"would deactivate {orphans} of {active} active jobs (> {max_ratio:.0%} limit {limit}); "
            "check the breakdown, then rerun with --allow-large-sweep"
        )
        logger.error("Orphan sweep refused: %s", reason)
        return SweepResult(**found, skipped_reason=reason)

    if dry_run:
        await _log_top_companies(session, params)
        logger.info("[DRY RUN] Would retire %d board(s) and deactivate %d job(s)", stale_boards, orphans)
        return SweepResult(**found, skipped_reason="dry_run")

    async def _delete_boards() -> int:
        result = await session.execute(text(_DELETE_STALE_BOARDS_SQL), params)
        await session.commit()
        return int(getattr(result, "rowcount", 0) or 0)

    boards_retired = await with_db_retry(
        _delete_boards,
        max_attempts=max_attempts,
        base_delay=base_delay,
        max_delay=max_delay,
        rollback=session.rollback,
    )

    async def _list_orphans() -> list:
        # Capped at the count the guard approved; anything left is picked up
        # (and guarded again) by the next run.
        result = await session.execute(text(_ORPHAN_IDS_SQL), {**params, "n": orphans})
        ids = [row[0] for row in result.fetchall()]
        await session.rollback()  # read only; release the snapshot before writing
        return ids

    orphan_ids = await with_db_retry(
        _list_orphans,
        max_attempts=max_attempts,
        base_delay=base_delay,
        max_delay=max_delay,
        rollback=session.rollback,
    )

    deactivated = 0
    for start in range(0, len(orphan_ids), batch_size):
        chunk = orphan_ids[start : start + batch_size]
        batch_ids: list = []

        async def _batch() -> int:
            batch_ids.clear()
            result = await session.execute(text(_DEACTIVATE_IDS_SQL), {"ids": chunk})
            batch_ids.extend(row[0] for row in result.fetchall())
            await session.commit()
            return len(batch_ids)

        n = await with_db_retry(
            _batch,
            max_attempts=max_attempts,
            base_delay=base_delay,
            max_delay=max_delay,
            rollback=session.rollback,
        )
        if batch_ids:
            await invalidate_job_detail_cache(batch_ids)
        deactivated += n
        if start + batch_size < len(orphan_ids):
            logger.info("Orphan sweep: deactivated %d job(s) so far", deactivated)

    logger.info("Orphan sweep retired %d board(s) and deactivated %d job(s)", boards_retired, deactivated)
    return SweepResult(**found, boards_retired=boards_retired, jobs_deactivated=deactivated)


async def _log_top_companies(session: AsyncSession, params: dict) -> None:
    rows = (await session.execute(text(_TOP_COMPANIES_SQL), params)).all()
    await session.rollback()
    if rows:
        logger.info(
            "Orphan sweep: top companies by orphaned jobs (check against the roster): %s",
            ", ".join(f"{row.source}/{row.company}={row.n}" for row in rows),
        )
