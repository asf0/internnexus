from __future__ import annotations

import asyncio
import gc
import logging
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace

from pipeline.stages.classification import reset_classifier_async, reset_local_classifier
from pipeline.infra.db import dispose_engines
from pipeline.infra.models import PipelineRunStatus
from internnexus_core.http_client import close_http_client
from pipeline.stages.cleanup import close_location_cache
from pipeline.runtime.commands import (
    CommandLease,
    claim_next_pending_command,
    mark_command_completed,
    mark_command_failed,
    release_command,
)
from pipeline.runtime.state import mark_unresumable_run_failed
from pipeline.runtime.sync_lock import AnotherRunActiveError, job_sync_lock, pipeline_run_lock

logger = logging.getLogger(__name__)


def trim_process_memory() -> None:
    """Return freed Python/native heap memory to the OS when possible."""
    gc.collect()

    # Lazy: optional platform module used only for Linux malloc trimming.
    import ctypes as _ctypes

    if sys.platform == "linux":
        try:
            _ctypes.CDLL("libc.so.6").malloc_trim(0)
        except Exception:  # noqa: BLE001  # malloc_trim is best-effort memory optimization
            pass


async def cleanup_step_resources(label: str = "") -> None:
    """Release per-step memory without disposing DB engines.

    The classifier singleton is reset by ``step_classify``'s own ``finally``;
    this only returns freed heap pages to the OS between steps.
    """
    logger.debug("Cleaning up step resources%s", f" for {label}" if label else "")
    trim_process_memory()


async def cleanup_resources() -> None:
    """Clean up global resources to free memory between pipeline runs."""
    logger.debug("Cleaning up resources...")

    # Close HTTP client connection pool
    try:
        await close_http_client()
        logger.debug("HTTP client closed")
    except Exception as e:  # noqa: BLE001  # cleanup must continue even if one resource fails
        logger.warning(f"Error closing HTTP client: {e}")

    # Close location cache
    try:
        close_location_cache()
        logger.debug("Location cache closed")
    except Exception as e:  # noqa: BLE001  # cleanup must continue even if one resource fails
        logger.warning(f"Error closing location cache: {e}")

    # Reset classifier singletons
    try:
        await reset_classifier_async()
        reset_local_classifier()
        logger.debug("Classifier reset")
    except Exception as e:  # noqa: BLE001  # cleanup must continue even if one resource fails
        logger.warning(f"Error resetting classifier: {e}")

    # Dispose database engines
    try:
        await dispose_engines()
        logger.debug("Database engines disposed")
    except Exception as e:  # noqa: BLE001  # cleanup must continue even if one resource fails
        logger.warning(f"Error disposing database engines: {e}")

    # Force garbage collection and return fragmented native heap pages to the OS.
    trim_process_memory()
    logger.debug("Resource cleanup completed")


async def resolve_resume_run_id(*, resume_requested: bool, get_incomplete_run, logger):
    if not resume_requested:
        return None
    incomplete = await get_incomplete_run()
    if incomplete:
        logger.info(f"Resuming run: {incomplete.id}")
        return incomplete.id
    logger.info("No incomplete run found, starting new run")
    return None


_SYNC_STEPS = {"ingest"}
_VALID_STEPS = {"ingest", "cleanup", "classify", "embed"}

#: Runner attributes an admin command overrides for its own run only.
_COMMAND_RUNNER_OPTIONS = ("dry_run", "process_all", "test_mode", "limit", "resume_run_id", "run_id")

#: A failed run is resumed at most this many times in a row by the continuous
#: loop; after that a fresh run starts, so a step that always fails (e.g. bad
#: embedding credentials) cannot starve ingest forever.
MAX_CONSECUTIVE_RESUMES = 3


class AIStepSkippedError(RuntimeError):
    """An explicitly requested AI step could not run: its endpoint is unreachable."""


def _raise_if_skipped(runner, step: str) -> None:
    # Inside a full run a skipped AI step is fine (ingest and the lifecycle
    # still ran). An explicitly requested step that did nothing must not
    # report success, or an admin command would show "completed".
    if step in (getattr(runner, "results", None) or {}).get("ai_steps_skipped", []):
        raise AIStepSkippedError(f"step '{step}' skipped: AI endpoint unreachable")


def _forget_skip(runner, step: str) -> None:
    results = getattr(runner, "results", None)
    if isinstance(results, dict) and step in results.get("ai_steps_skipped", []):
        results["ai_steps_skipped"].remove(step)


@asynccontextmanager
async def _run_lock_unless_dry(runner) -> AsyncIterator[None]:
    """Hold the run lock for a step that writes; raise if another run is live."""
    if getattr(runner, "dry_run", False):
        yield
        return
    async with pipeline_run_lock() as held:
        if not held:
            raise AnotherRunActiveError("another pipeline run is active")
        yield


async def run_selected_step(runner, args) -> None:
    if args.step == "delete_inactive":
        raise ValueError("delete_inactive requires run-scoped sightings; use --step ingest --delete-inactive")
    if args.step not in _VALID_STEPS:
        raise ValueError(f"Unknown pipeline step: {args.step!r}")
    if args.step in _SYNC_STEPS:
        async with _run_lock_unless_dry(runner), job_sync_lock():
            ingest = await runner.step_ingest(None)
            if args.delete_inactive:
                await runner.finalize_sync(None, ingest)
                await runner.sweep_orphans(None)
            elif not runner.dry_run:
                # Snapshot mode has no sightings of its own, but old
                # sightings and pipeline_runs rows are still pruned.
                try:
                    await runner.cleanup_sync_sightings(None if ingest.snapshot_mode else ingest.sync_id)
                except Exception:  # noqa: BLE001  # housekeeping must not fail the step
                    logger.exception("Pruning old sightings and pipeline runs failed; continuing")
    elif args.step == "cleanup":
        await runner.step_cleanup(None, test_mode=args.test, limit=args.limit)
    elif args.step == "classify":
        _forget_skip(runner, "classify")
        # Asked for explicitly: jobs an earlier run in this process rejected are tried again.
        runner._classify_rejected_ids = set()
        runner._rejected_ids_run_id = None
        try:
            await runner.step_classify(None, limit=args.limit)
        finally:
            await cleanup_step_resources("classify")
        _raise_if_skipped(runner, "classify")
    elif args.step == "embed":
        _forget_skip(runner, "embed")
        try:
            await runner.step_embed(None)
        finally:
            await cleanup_step_resources("embed")
        _raise_if_skipped(runner, "embed")


async def run_pipeline_command(runner, command, logger) -> None:
    if not _ingests(command):
        await _execute_pipeline_command(runner, command, logger)
        return
    # A command that ingests must not run beside another live run. Hand it
    # back to pending (not failed, not completed) so the next invocation takes it.
    async with pipeline_run_lock() as held:
        if not held:
            logger.warning("Pipeline command %s left pending: another pipeline run is active", command.id)
            await release_command(command.id, getattr(command, "started_at", None))
            return
        await _execute_pipeline_command(runner, command, logger)


async def _execute_pipeline_command(runner, command, logger) -> None:
    logger.info("Claimed pipeline command %s (step=%s)", command.id, command.step or "full")
    # The command's options apply to this command only: the runner is shared
    # with later scheduled runs in continuous mode, so they are restored.
    saved = {name: getattr(runner, name, None) for name in _COMMAND_RUNNER_OPTIONS}
    # command.skip_discover is ignored: the discovery step was retired. The
    # column and its admin-API field still exist and are inert.
    runner.dry_run = bool(command.dry_run)
    runner.process_all = bool(command.process_all)
    runner.test_mode = bool(command.test_mode)
    runner.limit = command.limit
    runner.resume_run_id = None
    runner.run_id = None

    lease = CommandLease(command.id, getattr(command, "started_at", None))
    try:
        try:
            async with lease:
                if command.step:
                    args = SimpleNamespace(
                        step=command.step,
                        delete_inactive=False,
                        test=bool(command.test_mode),
                        limit=command.limit,
                    )
                    await run_selected_step(runner, args)
                    outcome = {"step": command.step}
                else:
                    outcome = await runner.run()
            await mark_command_completed(
                command.id, outcome, getattr(runner, "run_id", None), claimed_at=lease.started_at
            )
        except AIStepSkippedError as exc:
            # Recorded as failed for the admin, but it is not a pipeline crash:
            # don't propagate into the continuous loop's error backoff.
            logger.info("Pipeline command %s not run: %s", command.id, exc)
            await mark_command_failed(command.id, exc, getattr(runner, "run_id", None), claimed_at=lease.started_at)
        except Exception as exc:  # noqa: BLE001  # record command failure, then re-raise
            await mark_command_failed(command.id, exc, getattr(runner, "run_id", None), claimed_at=lease.started_at)
            raise
    finally:
        runner.last_command_run_id = getattr(runner, "run_id", None)
        for name, value in saved.items():
            setattr(runner, name, value)


def _ingests(command) -> bool:
    """Whether running ``command`` for real fetches boards (a full run or the ingest step)."""
    return not command.dry_run and command.step in (None, "ingest")


async def run_pending_commands(runner, logger) -> tuple[int, bool, int]:
    """Claim and run pending admin commands; return (ran, ingested, failed).

    At most one ingest-performing command (a non-dry-run full run or ``ingest``
    step) executes per call: two ingests minutes apart would compress the
    two-strike window. A later full-run command is completed as merged into an
    earlier full-run one. Any other later ingest-performing command is put back
    to pending and processing stops, leaving it for the next invocation.
    ``ingested`` is true once one started (succeeded or failed), so the caller
    does not ingest again on top of it. A failed command is recorded as failed
    and does not stop the others. If another live process holds the run lock,
    nothing is claimed and ``(0, False, 0)`` is returned.
    """
    async with pipeline_run_lock() as held:
        if not held:
            logger.warning("Another pipeline run is active; not claiming pending commands")
            return 0, False, 0
        return await _drain_pending_commands(runner, logger)


def _full_run_subsumes(prev, command) -> bool:
    """Whether an earlier succeeded full run already satisfies ``command``."""
    if getattr(command, "process_all", False) and not getattr(prev, "process_all", False):
        return False
    if getattr(prev, "test_mode", False) and not getattr(command, "test_mode", False):
        return False
    prev_limit = getattr(prev, "limit", None)
    cmd_limit = getattr(command, "limit", None)
    if prev_limit is not None and (cmd_limit is None or prev_limit < cmd_limit):
        return False
    return True


async def _drain_pending_commands(runner, logger) -> tuple[int, bool, int]:
    ran = failed = 0
    ingested = False
    completed_full_run = None
    completed_full_run_id = None
    while (command := await claim_next_pending_command()) is not None:
        if _ingests(command) and ingested:
            claimed_at = getattr(command, "started_at", None)
            if (
                completed_full_run is not None
                and command.step is None
                and _full_run_subsumes(completed_full_run, command)
            ):
                ran += 1
                logger.info("Pipeline command %s merged into the full run already made by this invocation", command.id)
                await mark_command_completed(
                    command.id,
                    {"merged": True, "reason": "a full run already ran in this invocation"},
                    completed_full_run_id,
                    claimed_at=claimed_at,
                )
                continue
            logger.info("Pipeline command %s left pending: an ingest already ran in this invocation", command.id)
            await release_command(command.id, claimed_at)
            break
        ran += 1
        command_ingests = _ingests(command)
        if command_ingests:
            ingested = True
        try:
            await run_pipeline_command(runner, command, logger)
        except Exception:  # noqa: BLE001  # already recorded on the command; keep going
            failed += 1
            logger.exception("Pipeline command %s failed", command.id)
        else:
            if command_ingests and command.step is None and completed_full_run is None:
                completed_full_run = command
                completed_full_run_id = getattr(runner, "last_command_run_id", None)
    return ran, ingested, failed


async def run_continuous_loop(*, runner, interval: int, get_incomplete_run, logger) -> None:
    backoff = 1
    resume_attempts: dict = {}
    while True:
        try:
            command = await claim_next_pending_command()
            if command is not None:
                await run_pipeline_command(runner, command, logger)
            else:
                await runner.run()
            backoff = 1
            resume_attempts.clear()
            runner.resume_run_id = None
            await cleanup_resources()
        except KeyboardInterrupt:
            logger.info("Interrupted, exiting...")
            await cleanup_resources()
            break
        except Exception:  # noqa: BLE001  # continuous loop: any pipeline error triggers backoff
            logger.exception("Pipeline error")
            backoff_multiplier = min(backoff, runner.config.pipeline.max_backoff_multiplier)
            sleep_time = runner.config.pipeline.backoff_on_error * backoff_multiplier
            logger.warning(f"Backing off for {sleep_time}s (multiplier: {backoff_multiplier}x)")
            await cleanup_resources()
            await asyncio.sleep(sleep_time)
            backoff += 1
            incomplete = await get_incomplete_run()
            if incomplete is None:
                continue
            resume_attempts[incomplete.id] = resume_attempts.get(incomplete.id, 0) + 1
            if resume_attempts[incomplete.id] > MAX_CONSECUTIVE_RESUMES:
                logger.error(
                    "Run %s failed %d times in a row; abandoning it and starting a fresh run",
                    incomplete.id,
                    resume_attempts[incomplete.id],
                )
                if getattr(incomplete, "status", None) == PipelineRunStatus.running:
                    try:
                        await mark_unresumable_run_failed(
                            incomplete.id,
                            f"abandoned after {MAX_CONSECUTIVE_RESUMES} consecutive resume failures",
                        )
                    except Exception:  # noqa: BLE001  # best effort; continue to next iteration
                        logger.exception("Failed to mark abandoned running row %s as failed", incomplete.id)
                runner.resume_run_id = None
            else:
                runner.resume_run_id = incomplete.id
            continue

        logger.info(f"Sleeping for {interval}s...")
        await asyncio.sleep(interval)
