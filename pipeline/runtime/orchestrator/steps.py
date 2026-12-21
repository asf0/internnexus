"""Per-step execution methods for :class:`PipelineRunner`."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from internnexus_core.embedding import EmbeddingAuthError
from pipeline.infra.embedding import QueryEmbeddingService
from pipeline.stages.classification import (
    get_classifier,
    get_local_classifier,
    reset_classifier_async,
    reset_local_classifier,
)
from pipeline.stages.classification.llm_client import ClassificationUnavailableError
from pipeline.stages.cleanup import cleanup_locations
from pipeline.infra.db import AsyncSessionLocal
from pipeline.repositories.filter_fields_fill import fill_filter_fields
from pipeline.stages.embeddings import generate_embeddings
from pipeline.stages.ingest import IngestResult, fetch_and_ingest, mark_stale_jobs_inactive
from pipeline.infra.settings import get_settings
from pipeline.runtime import PipelineStateManager, health, run_and_report_health
from pipeline.runtime.classify_step import run_classify_step
from pipeline.runtime.orchestrator.summary import _log_step_rate
from pipeline.runtime.services import trim_process_memory

if TYPE_CHECKING:
    from pipeline.runtime.orchestrator.runner_protocol import RunnerProtocol

    _Base = RunnerProtocol
else:
    _Base = object

logger = logging.getLogger(__name__)

AI_ENDPOINT_UNREACHABLE = "ai_endpoint_unreachable"


class IngestMostlyFailedError(RuntimeError):
    """Nearly every board attempted by an ingest failed: the run must not be recorded as completed."""


def _ai_base_url(step_name: str) -> str:
    settings = get_settings()
    if step_name == "classify":
        return settings.openai_classification_url or settings.openai_base_url
    return settings.openai_base_url


def _create_ephemeral_embedder() -> QueryEmbeddingService | None:
    """Create an in-memory embedding client for classifying unembedded (>120d) jobs."""
    try:
        return QueryEmbeddingService()
    except Exception as exc:  # noqa: BLE001  # ephemeral embedding is an optimization; fall back to LLM
        logger.warning("Could not initialize ephemeral embedder for classify; escalating unembedded jobs to LLM: %s", exc)
        return None


def _local_confidence_threshold(config_threshold: float) -> float:
    settings = get_settings()
    env_threshold = getattr(settings, "classification_local_confidence_threshold", None)
    return env_threshold if env_threshold is not None else config_threshold


class StepsMixin(_Base):
    """Individual pipeline steps, each timed and state-tracked."""

    async def run_health_checks(self) -> bool:
        if not self.config.health_check.enabled:
            logger.info("Health checks disabled in config")
            return True

        logger.info("=" * 60)
        logger.info("Running health checks...")
        logger.info("=" * 60)

        all_healthy = await run_and_report_health()

        if not all_healthy:
            logger.error("Health checks failed. Use --skip-check to bypass.")
            return False

        logger.info("All health checks passed")
        return True

    async def _run_overlap_ai_worker(self, stop_event: asyncio.Event) -> None:
        """Continuously embed and classify newly ingested jobs while ingest streams boards.

        Best-effort background worker: never fails ingest. Any jobs remaining after
        ingest finishes are picked up by the normal post-ingest embed/classify steps.

        Classification tries each job at most once during the overlap. Those
        the LLM rejected are not tried again this run; those left without an
        answer (e.g. an outage) are tried again by the classify step.
        """
        classifier = None
        classifier_created = False
        deferred_ids: set[UUID] = set()
        try:
            poll_seconds = float(self.config.pipeline.overlap_ai_poll_seconds)
            embed_url = _ai_base_url("embed")
            classify_url = _ai_base_url("classify")
            embed_reachable = await health.ai_endpoint_reachable(embed_url)
            llm_reachable = (
                embed_reachable if classify_url == embed_url else await health.ai_endpoint_reachable(classify_url)
            )
            local_classifier = get_local_classifier()

            if not embed_reachable and not llm_reachable and local_classifier is None:
                logger.info("Background AI overlap skipped: no AI endpoint or local classifier available")
                return

            settings = get_settings()
            pool_capacity = settings.db_pool_size + settings.db_max_overflow
            # Reserve connections for ingest, sync lock, run lock, state manager, and embed's cursor session.
            bg_parallel_batches = max(1, min(self.config.embeddings.parallel_batches, pool_capacity - 5))
            threshold = _local_confidence_threshold(self.config.classify.local_confidence_threshold)
            ephemeral_embedder = (
                _create_ephemeral_embedder() if (local_classifier is not None and embed_reachable) else None
            )
            if llm_reachable:
                classifier = get_classifier()
                classifier_created = True
            embed_enabled = embed_reachable
            classify_enabled = llm_reachable or local_classifier is not None

            logger.info(
                "Started background AI overlap during ingest (embed=%s, parallel_batches=%d, classify=%s, poll=%.0fs)",
                embed_enabled,
                bg_parallel_batches,
                classify_enabled,
                poll_seconds,
            )

            # Wait briefly before the first sweep so initial boards can commit;
            # back off up to 60s when consecutive sweeps find no work so slow
            # rate-limited sources do not trigger repeated empty DB scans.
            max_idle_wait = max(poll_seconds * 4.0, 60.0)
            wait_seconds = min(10.0, poll_seconds)
            while not stop_event.is_set():
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=wait_seconds)
                    break
                except TimeoutError:
                    pass

                sweep_work = 0

                if embed_enabled and not stop_event.is_set():
                    try:
                        s, e = await generate_embeddings(
                            batch_size=self.config.embeddings.batch_size,
                            parallel_batches=bg_parallel_batches,
                            log_exact_remaining=False,
                            quiet_when_empty=True,
                            stop_event=stop_event,
                        )
                        self._bg_embed_success += s
                        self._bg_embed_errors += e
                        sweep_work += s
                    except EmbeddingAuthError as exc:
                        logger.warning(
                            "Background embedding stopped due to auth error (final embed step will handle it): %s", exc
                        )
                        embed_enabled = False
                        ephemeral_embedder = None
                    except asyncio.CancelledError:
                        raise
                    except Exception:  # noqa: BLE001  # background overlap must never fail ingest
                        logger.exception(
                            "Background embedding sweep failed; deferring remaining work to post-ingest step"
                        )
                        embed_enabled = False

                if classify_enabled and not stop_event.is_set():
                    try:
                        async with AsyncSessionLocal() as db:
                            c_res = await run_classify_step(
                                db=db,
                                classifier=classifier,
                                commit_batch_size=self.classify_commit_batch_size,
                                max_attempts=self.config.classify.max_attempts,
                                local_classifier=local_classifier,
                                confidence_threshold=threshold,
                                ephemeral_embedder=ephemeral_embedder,
                                ephemeral_embed_batch_size=self.config.embeddings.api_batch_size,
                                embedder_shares_llm_endpoint=embed_url == classify_url,
                                quiet_when_empty=True,
                                stop_event=stop_event,
                                rejected_ids=self._classify_rejected_ids,
                                deferred_ids=deferred_ids,
                            )
                        self._bg_classify_success += c_res.success_count
                        self._bg_classify_local += c_res.local_count
                        # Deferred jobs are not errors yet: the classify step tries them again.
                        self._bg_classify_errors += c_res.rejected_count
                        sweep_work += c_res.success_count
                        if c_res.stop_error is not None:
                            logger.warning(
                                "Background LLM classification stopped (the final classify step will retry): %s",
                                c_res.stop_error,
                            )
                            classifier = None
                            classify_enabled = local_classifier is not None
                            if embed_url == classify_url and isinstance(
                                c_res.stop_error, ClassificationUnavailableError
                            ):
                                ephemeral_embedder = None
                    except EmbeddingAuthError as exc:
                        logger.warning("Background ephemeral embedding hit auth error; disabling it: %s", exc)
                        ephemeral_embedder = None
                    except asyncio.CancelledError:
                        raise
                    except Exception:  # noqa: BLE001  # background overlap must never fail ingest
                        logger.exception(
                            "Background classification sweep failed; deferring remaining work to post-ingest step"
                        )
                        classify_enabled = False

                if not embed_enabled and not classify_enabled:
                    break
                wait_seconds = poll_seconds if sweep_work > 0 else min(max(wait_seconds * 2.0, poll_seconds), max_idle_wait)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001  # setup errors in background overlap must never fail ingest
            logger.exception("Background AI overlap failed to start; deferring AI work to post-ingest steps")
        finally:
            if classifier_created:
                # Also drops a stopped client, so the classify step starts with a fresh one.
                await reset_classifier_async()
            reset_local_classifier()
            if self._bg_embed_success or self._bg_classify_success:
                logger.info(
                    "Background AI overlap finished: %d embedded, %d classified (%d local)",
                    self._bg_embed_success,
                    self._bg_classify_success,
                    self._bg_classify_local,
                )

    async def step_ingest(self, state: PipelineStateManager | None) -> IngestResult:
        step_start = time.time()
        step_name = "ingest"

        if self.dry_run:
            logger.info("[DRY RUN] Would fetch jobs from APIs and scrapers")
            return IngestResult.empty(uuid4())

        try:
            sync_id = UUID(str(state.run_id)) if state is not None and state.run_id is not None else uuid4()
        except ValueError:
            sync_id = uuid4()

        stop_overlap = asyncio.Event()
        overlap_task: asyncio.Task[None] | None = None
        if getattr(self, "_overlap_ai_during_ingest", False):
            overlap_task = asyncio.create_task(
                self._run_overlap_ai_worker(stop_overlap),
                name="pipeline-ai-overlap",
            )

        ingest_failed = False
        try:
            result = await fetch_and_ingest(
                api_fetch_concurrency=self.config.api.fetch_concurrency,
                not_found_cooldown_hours=self.config.api.slug_404_cooldown_hours,
                slug_chunk_size=self.config.ingest.slug_chunk_size,
                upsert_batch_size=self.config.ingest.upsert_batch_size,
                sync_id=sync_id,
            )
            self.step_times[step_name] = time.time() - step_start
        except BaseException:
            ingest_failed = True
            raise
        finally:
            if overlap_task is not None:
                stop_overlap.set()
                if ingest_failed:
                    overlap_task.cancel()
                    await asyncio.gather(overlap_task, return_exceptions=True)
                else:
                    await overlap_task

        # Before the step is recorded as complete: a failed run does not count
        # towards sync.board_stale_runs (only completed runs do), and a resume
        # redoes ingest.
        max_failed_ratio = self.config.sync.max_failed_board_ratio
        if result.boards_requested > 0 and result.incomplete_board_ratio >= max_failed_ratio:
            raise IngestMostlyFailedError(
                f"{result.boards_incomplete} of {result.boards_requested} requested boards failed or were incomplete "
                f"({result.incomplete_board_ratio:.0%}, limit sync.max_failed_board_ratio={max_failed_ratio:.0%}); "
                "treating the run as failed (network or provider outage?)"
            )

        logger.info(f"Step 'ingest' completed in {self.step_times[step_name]:.1f}s")
        _log_step_rate(step_name, self.step_times[step_name], result.total_fetched)

        self.results.update(result.to_metadata())

        if state:
            await state.mark_step_complete(step_name, result.to_metadata())

        trim_process_memory()
        return result

    async def step_cleanup(
        self,
        state: PipelineStateManager | None,
        since=None,
        test_mode: bool = False,
        limit: int | None = None,
    ) -> int:
        step_start = time.time()
        step_name = "cleanup"

        if self.dry_run:
            logger.info("[DRY RUN] Would normalize locations for jobs")
            if self.process_all:
                # Read-only. How much a one-time full fill would write.
                async with AsyncSessionLocal() as session:
                    await fill_filter_fields(session, since=None, limit=limit, dry_run=True)
            return 0

        # Bound the raw normalization UPDATEs to rows seen since the last
        # completed run; unscoped they re-scan the entire jobs table every
        # cycle. `--process-all` still forces a full pass.
        normalize_since = None
        if since is None and not self.process_all:
            normalize_since = await self.get_last_completed_run_started_at_func()
            if normalize_since is not None:
                logger.info(f"Scoping raw location normalization to jobs seen since {normalize_since}")

        count = await cleanup_locations(
            since=since,
            normalize_since=normalize_since,
            process_all=self.process_all,
            test_mode=test_mode,
            limit=limit,
            parse_concurrency=self.config.cleanup.parse_concurrency,
            chunk_size=self.config.cleanup.chunk_size,
            location_cache_max_size=self.config.cleanup.location_cache_max_size,
            warm_batch=self.config.cleanup.warm_batch,
        )
        self.step_times[step_name] = time.time() - step_start
        logger.info(f"Step 'cleanup' completed in {self.step_times[step_name]:.1f}s")
        _log_step_rate(step_name, self.step_times[step_name], count)

        if state:
            await state.mark_step_complete(step_name)

        trim_process_memory()
        return count

    async def _record_ai_step_skipped(self, state: PipelineStateManager | None, step_name: str) -> None:
        logger.warning(
            "Skipping step '%s': AI endpoint unreachable. Pending jobs stay queued for the next run.",
            step_name,
        )
        skipped = self.results.setdefault("ai_steps_skipped", [])
        if step_name not in skipped:
            skipped.append(step_name)
        if state:
            await state.mark_step_complete(step_name, {f"{step_name}_skipped": AI_ENDPOINT_UNREACHABLE})

    async def skip_if_ai_unreachable(self, state: PipelineStateManager | None, step_name: str) -> bool:
        """Skip an AI-backed step, without failing the run, when its endpoint is down.

        The step is recorded as complete with a ``skipped`` marker so a resume
        does not retry it, and listed in ``results["ai_steps_skipped"]``. No
        job is touched, so the NULL-category / NULL-embedding queues are
        intact and the next run with a reachable endpoint backfills them.
        """
        if await health.ai_endpoint_reachable(_ai_base_url(step_name)):
            return False
        await self._record_ai_step_skipped(state, step_name)
        return True

    async def step_embed(self, state: PipelineStateManager | None) -> tuple[int, int]:
        step_start = time.time()
        step_name = "embed"

        if self.dry_run:
            logger.info("[DRY RUN] Would generate embeddings for jobs without them")
            return 0, 0

        if await self.skip_if_ai_unreachable(state, step_name):
            return 0, 0

        success, errors = await generate_embeddings(
            batch_size=self.config.embeddings.batch_size,
            parallel_batches=self.config.embeddings.parallel_batches,
        )
        self.step_times[step_name] = time.time() - step_start
        logger.info(f"Step 'embed' completed in {self.step_times[step_name]:.1f}s")
        _log_step_rate(step_name, self.step_times[step_name], success)

        if state:
            await state.mark_step_complete(step_name)

        return success, errors

    async def step_classify(self, state: PipelineStateManager | None, limit: int | None = None) -> tuple[int, int]:
        """Classify jobs without categories using local cascade + LLM fallback."""
        step_start = time.time()
        step_name = "classify"

        if self.dry_run:
            logger.info("[DRY RUN] Would classify jobs without categories")
            return 0, 0

        local_classifier = get_local_classifier()
        classify_url = _ai_base_url(step_name)
        embed_url = _ai_base_url("embed")
        llm_reachable = await health.ai_endpoint_reachable(classify_url)
        if not llm_reachable and local_classifier is None:
            await self._record_ai_step_skipped(state, step_name)
            return 0, 0

        threshold = _local_confidence_threshold(self.config.classify.local_confidence_threshold)

        ephemeral_embedder = None
        if local_classifier is not None:
            embed_reachable = llm_reachable if embed_url == classify_url else await health.ai_endpoint_reachable(embed_url)
            if embed_reachable:
                ephemeral_embedder = _create_ephemeral_embedder()

        if not llm_reachable and local_classifier is not None:
            logger.warning(
                "Classification LLM endpoint unreachable; running local classifier only "
                "(low-confidence and unembedded jobs stay queued for the next run)"
            )

        async with AsyncSessionLocal() as db:
            classifier = get_classifier() if llm_reachable else None
            try:
                result = await run_classify_step(
                    db=db,
                    classifier=classifier,
                    commit_batch_size=self.classify_commit_batch_size,
                    max_attempts=self.config.classify.max_attempts,
                    limit=limit,
                    local_classifier=local_classifier,
                    confidence_threshold=threshold,
                    ephemeral_embedder=ephemeral_embedder,
                    ephemeral_embed_batch_size=self.config.embeddings.api_batch_size,
                    embedder_shares_llm_endpoint=embed_url == classify_url,
                    rejected_ids=self._classify_rejected_ids,
                )
            finally:
                if classifier is not None:
                    await reset_classifier_async()
                reset_local_classifier()

        if result.stop_error is not None:
            # Like a rejected embedding key: the step fails and is not recorded
            # as complete, so a resume runs it again. What was classified is kept.
            logger.error(
                "Step 'classify' lost its LLM endpoint: %d job(s) classified, the rest stay pending",
                result.success_count,
            )
            raise result.stop_error

        self.results["jobs_classified_locally"] = result.local_count
        self.step_times[step_name] = time.time() - step_start
        logger.info(f"Step 'classify' completed in {self.step_times[step_name]:.1f}s")
        _log_step_rate(step_name, self.step_times[step_name], result.success_count)

        if state:
            await state.mark_step_complete(step_name)

        return result.success_count, result.error_count

    async def step_mark_stale_jobs(
        self,
        state: PipelineStateManager | None,
        sync_id: UUID,
    ) -> int:
        """Mark jobs that were not seen this run as inactive."""
        step_start = time.time()
        step_name = "mark_stale_jobs"

        if self.dry_run:
            logger.info("[DRY RUN] Would mark stale jobs as inactive")
            return 0

        batch_size = self.config.sync.sync_batch_size
        retry_options = self.config.retry

        async with AsyncSessionLocal() as session:
            logger.info("Marking jobs absent from sync %s inactive...", sync_id)
            count = await mark_stale_jobs_inactive(
                session,
                sync_id,
                batch_size=batch_size,
                max_attempts=retry_options.db_max_attempts,
                base_delay=retry_options.db_base_delay_seconds,
                max_delay=retry_options.db_max_delay_seconds,
            )
            logger.info("Marked %d stale jobs as inactive", count)

        self.step_times[step_name] = time.time() - step_start
        logger.info(f"Step 'mark_stale_jobs' completed in {self.step_times[step_name]:.1f}s")
        _log_step_rate(step_name, self.step_times[step_name], count)

        return count
