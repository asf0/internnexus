"""Sync-safety assessment and stale-job finalization."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from pipeline.infra.db import AsyncSessionLocal
from pipeline.stages.ingest import IngestResult
from pipeline.domain.sync_result import SYNC_SOURCES
from pipeline.repositories.board_snapshots import is_bootstrap_complete, mark_bootstrap_complete
from pipeline.repositories.orphan_sweep import SweepResult, sweep_orphaned_jobs
from pipeline.repositories.sightings import (
    count_stale_jobs,
    delete_sightings,
    get_previous_successful_source_counts,
    get_sighting_counts,
    prune_abandoned_sightings,
    prune_expired_pipeline_runs,
)
from pipeline.runtime import PipelineStateManager

if TYPE_CHECKING:
    from pipeline.runtime.orchestrator.runner_protocol import RunnerProtocol

    _Base = RunnerProtocol
else:
    _Base = object

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SyncSafetyAssessment:
    safe: bool
    reasons: tuple[str, ...]
    stale_count: int
    source_counts: dict[str, int]
    previous_source_counts: dict[str, int] | None
    incomplete_sources: tuple[str, ...] = ()
    # Reasons that say the fetch itself looks broken (no sightings, sharp
    # drops against the previous run). Unlike incompleteness and the
    # seen-to-stale ratio, these also veto the bootstrap hand-over.
    volume_reasons: tuple[str, ...] = ()


def _assess_sync_safety(
    ingest: IngestResult,
    *,
    source_counts: dict[str, int],
    previous_source_counts: dict[str, int] | None,
    stale_count: int,
    config,
) -> SyncSafetyAssessment:
    reasons: list[str] = []
    volume_reasons: list[str] = []
    incomplete_sources = sorted(source for source in SYNC_SOURCES if not ingest.source_complete.get(source, False))
    if incomplete_sources:
        reasons.append(f"incomplete sources: {', '.join(incomplete_sources)}")

    current_total = sum(source_counts.values())
    if current_total <= 0:
        volume_reasons.append("current run has no persisted sightings")

    if previous_source_counts:
        previous_total = sum(previous_source_counts.values())
        if previous_total > 0 and current_total < previous_total * config.min_total_sighting_ratio:
            volume_reasons.append(
                f"total sightings {current_total} below {config.min_total_sighting_ratio:.0%} of previous {previous_total}"
            )
        for source, previous_count in previous_source_counts.items():
            current_count = source_counts.get(source, 0)
            if previous_count > 0 and current_count < previous_count * config.min_source_sighting_ratio:
                volume_reasons.append(
                    f"{source} sightings {current_count} below "
                    f"{config.min_source_sighting_ratio:.0%} of previous {previous_count}"
                )

    reasons.extend(volume_reasons)
    if stale_count >= config.min_stale_guard_count:
        if current_total <= 0 or current_total / stale_count < config.min_fetched_to_stale_ratio:
            reasons.append(f"sighting/stale ratio is unsafe ({current_total} seen, {stale_count} stale)")

    return SyncSafetyAssessment(
        safe=not reasons,
        reasons=tuple(reasons),
        stale_count=stale_count,
        source_counts=source_counts,
        previous_source_counts=previous_source_counts,
        incomplete_sources=tuple(incomplete_sources),
        volume_reasons=tuple(volume_reasons),
    )


def bootstrap_handover_blockers(
    ingest: IngestResult,
    assessment: SyncSafetyAssessment,
    *,
    min_board_coverage: float,
) -> list[str]:
    """Why the snapshot bootstrap may not be completed this run (empty: it may).

    The hand-over runs no global mark-stale, so incompleteness and the
    seen-to-stale ratio (dominated by the legacy backlog this hand-over exists
    to clear) do not block it. What does: volume checks that say the fetch
    looks broken, a configured source that produced nothing, or too few
    boards fetched to describe the roster. A source with no slugs in the
    roster cannot produce anything and does not block.
    """
    blockers = list(assessment.volume_reasons)
    candidates = SYNC_SOURCES if ingest.configured_sources is None else ingest.configured_sources
    empty_sources = sorted(source for source in candidates if ingest.source_counts.get(source, 0) <= 0)
    if empty_sources:
        blockers.append(f"no jobs fetched from: {', '.join(empty_sources)}")
    if ingest.boards_fetched <= 0:
        blockers.append("no boards fetched")
    else:
        coverage = (ingest.boards_fetched - ingest.boards_incomplete) / ingest.boards_fetched
        if coverage < min_board_coverage:
            blockers.append(f"board coverage {coverage:.1%} below {min_board_coverage:.0%}")
    return blockers


class SyncSafetyMixin(_Base):
    """Guards that must pass before any stale-job mutation runs."""

    async def assess_sync(
        self,
        ingest: IngestResult,
        session: AsyncSession | None = None,
    ) -> SyncSafetyAssessment:
        """Read authoritative counts and reject unsafe synchronization before writes."""

        async def read_inputs(active_session: AsyncSession):
            source_counts = await get_sighting_counts(active_session, ingest.sync_id)
            stale_count = await count_stale_jobs(active_session, ingest.sync_id)
            previous_counts = await get_previous_successful_source_counts(
                active_session,
                exclude_sync_id=ingest.sync_id,
            )
            return source_counts, stale_count, previous_counts

        if session is None:
            async with AsyncSessionLocal() as owned_session:
                source_counts, stale_count, previous_counts = await read_inputs(owned_session)
        else:
            source_counts, stale_count, previous_counts = await read_inputs(session)
        logger.info(
            (
                "Sync safety inputs for %s: current=%s previous=%s stale=%d "
                "complete=%s fetch_errors=%s thresholds="
                "{total_ratio=%.3f, source_ratio=%.3f, stale_guard=%d, "
                "seen_to_stale=%.3f}"
            ),
            ingest.sync_id,
            source_counts,
            previous_counts,
            stale_count,
            ingest.source_complete,
            ingest.fetch_error_counts,
            self.config.sync.min_total_sighting_ratio,
            self.config.sync.min_source_sighting_ratio,
            self.config.sync.min_stale_guard_count,
            self.config.sync.min_fetched_to_stale_ratio,
        )
        assessment = _assess_sync_safety(
            ingest,
            source_counts=source_counts,
            previous_source_counts=previous_counts,
            stale_count=stale_count,
            config=self.config.sync,
        )
        self.results["source_counts"] = source_counts
        self.results["stale_jobs_detected"] = stale_count
        return assessment

    async def cleanup_sync_sightings(
        self,
        sync_id: UUID | None,
        session: AsyncSession | None = None,
    ) -> None:
        """Delete this run's sightings, then prune old sightings and pipeline runs.

        ``sync_id=None`` (snapshot mode records no sightings) only prunes.
        A dry run never writes or deletes anything.
        """
        if self.dry_run:
            logger.info("[DRY RUN] Would clean up job sightings and prune expired pipeline runs")
            return

        async def cleanup(active_session: AsyncSession) -> tuple[int, int, int]:
            deleted = await delete_sightings(active_session, sync_id) if sync_id is not None else 0
            pruned = await prune_abandoned_sightings(
                active_session,
                retention_days=self.config.sync.sightings_retention_days,
                batch_size=self.config.sync.sightings_cleanup_batch_size,
            )
            runs_pruned = await prune_expired_pipeline_runs(
                active_session,
                retention_days=self.config.sync.runs_retention_days,
                batch_size=self.config.sync.runs_cleanup_batch_size,
            )
            return deleted, pruned, runs_pruned

        if session is None:
            async with AsyncSessionLocal() as owned_session:
                deleted, pruned, runs_pruned = await cleanup(owned_session)
        else:
            deleted, pruned, runs_pruned = await cleanup(session)
        logger.info(
            "Cleaned %d current and %d abandoned job sightings, %d expired pipeline runs",
            deleted,
            pruned,
            runs_pruned,
        )

    async def _mark_bootstrap_complete(self, run_session: AsyncSession | None) -> None:
        if self.dry_run:
            logger.info("[DRY RUN] Would mark the snapshot bootstrap complete")
            return
        if run_session is None:
            async with AsyncSessionLocal() as bootstrap_session:
                await mark_bootstrap_complete(bootstrap_session)
        else:
            await mark_bootstrap_complete(run_session)

    async def finalize_sync(
        self,
        state: PipelineStateManager | None,
        ingest: IngestResult,
    ) -> int:
        """Finalize legacy bootstrap or acknowledge board-scoped reconciliation.

        Returns the number of jobs marked inactive. Jobs are never deleted.
        """
        run_session = getattr(state, "session", None)
        if ingest.snapshot_mode:
            try:
                await self.cleanup_sync_sightings(None)
            except Exception:  # noqa: BLE001  # housekeeping must not fail the run
                logger.exception("Pruning old sightings and pipeline runs failed; continuing")
            if state:
                await state.mark_step_complete(
                    "delete_inactive",
                    {"jobs_marked_inactive": ingest.jobs_deactivated},
                )
            return ingest.jobs_deactivated

        assessment = await self.assess_sync(ingest, session=run_session)
        handover_blockers = (
            bootstrap_handover_blockers(
                ingest, assessment, min_board_coverage=self.config.sync.bootstrap_min_board_coverage
            )
            if ingest.snapshot_bootstrap and not assessment.safe
            else []
        )
        if ingest.snapshot_bootstrap and not assessment.safe and handover_blockers:
            logger.error(
                "Snapshot bootstrap stays open for sync %s: %s",
                ingest.sync_id,
                "; ".join(handover_blockers),
            )
            self.results["bootstrap_blockers"] = handover_blockers
        if not assessment.safe and ingest.snapshot_bootstrap and not handover_blockers:
            # With ~10k boards some always fail, so "every source complete"
            # never happens and the sync would stay in bootstrap forever,
            # never deactivating anything. Hand over to per-board
            # reconciliation instead, without the global mark-stale. Jobs on
            # boards that never produced a snapshot are left to the orphan
            # sweep, which has its own guard.
            logger.warning(
                "Completing snapshot bootstrap for sync %s despite %s; skipping the global stale-job mark",
                ingest.sync_id,
                "; ".join(assessment.reasons),
            )
            await self.cleanup_sync_sightings(ingest.sync_id, session=run_session)
            await self._mark_bootstrap_complete(run_session)
            self.results["bootstrap_completed"] = True
            self.results["sync_skipped_reasons"] = list(assessment.reasons)
            if state:
                await state.mark_step_complete(
                    "delete_inactive",
                    {
                        "bootstrap_completed": True,
                        "sync_skipped_reasons": list(assessment.reasons),
                        "stale_jobs_detected": assessment.stale_count,
                        "source_counts": assessment.source_counts,
                    },
                )
            return 0

        if not assessment.safe:
            reasons = list(assessment.reasons)
            self.results["sync_skipped_reasons"] = reasons
            logger.error(
                "Skipping all stale-job mutations for sync %s: %s",
                ingest.sync_id,
                "; ".join(reasons),
            )
            if state:
                await state.mark_step_complete(
                    "delete_inactive",
                    {
                        "sync_skipped_reasons": reasons,
                        "stale_jobs_detected": assessment.stale_count,
                        "source_counts": assessment.source_counts,
                    },
                )
            await self.cleanup_sync_sightings(ingest.sync_id, session=run_session)
            return 0

        marked = await self.step_mark_stale_jobs(state, ingest.sync_id)
        await self.cleanup_sync_sightings(ingest.sync_id, session=run_session)

        if ingest.snapshot_bootstrap:
            await self._mark_bootstrap_complete(run_session)
            self.results["bootstrap_completed"] = True

        if state:
            await state.mark_step_complete(
                "delete_inactive",
                {"jobs_marked_inactive": marked},
            )
        return marked

    async def sweep_orphans(self, state: PipelineStateManager | None) -> SweepResult:
        """Retire stale boards and deactivate jobs no live board lists.

        Runs only once the snapshot model is in charge; during bootstrap the
        snapshot table does not yet describe every board.
        """
        config = self.config.sync
        if not config.sweep_enabled:
            logger.info("Orphan sweep disabled (sync.sweep_enabled=false)")
            return SweepResult(skipped_reason="disabled")

        allow_large = self.allow_large_sweep
        try:
            async with AsyncSessionLocal() as session:
                if not self.results.get("bootstrap_completed") and not await is_bootstrap_complete(session):
                    logger.info("Orphan sweep skipped: snapshot bootstrap not complete")
                    return SweepResult(skipped_reason="bootstrap_incomplete")
                retry = self.config.retry
                result = await sweep_orphaned_jobs(
                    session,
                    board_stale_days=config.board_stale_days,
                    board_stale_runs=config.board_stale_runs,
                    board_refresh_days=self.config.ingest.board_refresh_days_by_source,
                    max_ratio=config.max_sweep_ratio,
                    allow_large=allow_large,
                    dry_run=self.dry_run,
                    batch_size=config.sweep_batch_size,
                    max_attempts=retry.db_max_attempts,
                    base_delay=retry.db_base_delay_seconds,
                    max_delay=retry.db_max_delay_seconds,
                )
        except Exception as exc:  # noqa: BLE001  # the sweep must not abort cleanup/classify/embed
            logger.exception("Orphan sweep failed; continuing the run (see log for batches already committed)")
            result = SweepResult(skipped_reason=f"error: {exc}")
        else:
            if not self.dry_run:
                # One-shot: consumed by the first real (non-dry-run, non-failed)
                # sweep, so a long-lived process never keeps the guard off.
                self.allow_large_sweep = False
        self.results.update(result.to_metadata())
        if state:
            await state.mark_step_complete("delete_inactive", result.to_metadata())
        return result
