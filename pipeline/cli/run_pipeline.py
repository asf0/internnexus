#!/usr/bin/env python3
"""
Complete job pipeline: fetch jobs, cleanup, classify, and embed.

This script runs the full pipeline in canonical ``PIPELINE_STEPS`` order:
1. Ingest - Fetch postings, record sightings, and upsert changed jobs
2. Delete inactive - Deactivate (never delete) orphaned jobs via snapshot reconciliation and guarded sweep
3. Cleanup locations - Normalize city/state/country fields and fill job_type/work_mode
4. Generate embeddings - Create vector embeddings for job matching and local classification
5. Classify jobs - Local embedding+title classifier with LLM fallback

Run modes:
  - Full pipeline:    internnexus-pipeline
  - Continuous:       internnexus-pipeline --continuous
  - Single step:      internnexus-pipeline --step ingest|cleanup|classify|embed
  - Combined:         internnexus-pipeline --step ingest --delete-inactive
  - Dry run:          internnexus-pipeline --dry-run
  - Resume failed:    internnexus-pipeline --resume
  - Health check:     internnexus-pipeline --check

Examples:
  internnexus-pipeline                                  # Run full pipeline once
  internnexus-pipeline --step ingest                    # Only fetch new jobs
  internnexus-pipeline --step ingest --delete-inactive  # Fetch + delete stale jobs
  internnexus-pipeline --step cleanup                   # Normalize locations
  internnexus-pipeline --step cleanup --all             # Re-process ALL locations
  internnexus-pipeline --step cleanup --test            # Test mode: CSV output only
  internnexus-pipeline --step classify                  # Classify jobs without categories
  internnexus-pipeline --step classify --limit 100      # Classify only 100 jobs
  internnexus-pipeline --step embed                     # Only generate embeddings
  internnexus-pipeline -c                               # Run continuously
  internnexus-pipeline --dry-run                        # Preview without changes
  internnexus-pipeline --resume                         # Resume failed run
  internnexus-pipeline --check                          # Health checks only
"""

from __future__ import annotations

import asyncio
import logging
import sys

from pipeline.cli.args import build_parser
from pipeline.infra.logging_config import configure_logging
from pipeline.runtime import (
    clear_incomplete_runs,
    get_config,
    get_resumable_run,
    run_and_report_health,
)
from pipeline.runtime.orchestrator import PipelineRunner as _RuntimePipelineRunner
from pipeline.runtime.sync_lock import AnotherRunActiveError, pipeline_run_lock
from pipeline.runtime.services import (
    AIStepSkippedError,
    resolve_resume_run_id,
    run_continuous_loop,
    run_pending_commands,
    run_selected_step,
)

configure_logging()
logger = logging.getLogger(__name__)


async def run_continuous(runner: _RuntimePipelineRunner, interval: int):
    await run_continuous_loop(
        runner=runner,
        interval=interval,
        get_incomplete_run=get_resumable_run,
        logger=logger,
    )


def _build_runner(args, resume_run_id) -> _RuntimePipelineRunner:
    return _RuntimePipelineRunner(
        dry_run=args.dry_run,
        process_all=args.all,
        resume_run_id=resume_run_id,
        test_mode=args.test,
        limit=args.limit,
        allow_large_sweep=getattr(args, "allow_large_sweep", False),
    )


async def _exit_if_unhealthy(runner: _RuntimePipelineRunner, args) -> None:
    if not args.skip_check and not args.dry_run and not args.test:
        healthy = await runner.run_health_checks()
        if not healthy:
            sys.exit(1)


def _is_plain_run(args) -> bool:
    """A bare ``internnexus-pipeline`` (what production runs) serves admin commands.

    Any flag that narrows or changes the run (a step, resume, fresh, dry-run,
    limit, ...) is an explicit operator request, so pending commands are left
    for the next plain run or the continuous loop.
    """
    return not (
        args.step
        or args.resume
        or args.fresh
        or args.dry_run
        or args.test
        or args.all
        or args.limit
        or args.delete_inactive
        or getattr(args, "allow_large_sweep", False)
    )


async def _run_once(args) -> None:
    if args.check:
        if not await run_and_report_health(strict=True):
            sys.exit(1)
        return

    if args.step or args.dry_run:
        # Steps take the run lock themselves when they ingest; a dry run writes nothing.
        await _run_once_unlocked(args)
        return

    # Resume lookup, --fresh and the run itself must all happen under the run
    # lock: while it is held, any `running` row belongs to a dead process.
    async with pipeline_run_lock() as held:
        if not held:
            logger.warning("Another pipeline run is active; exiting without running")
            return
        await _run_once_unlocked(args)


async def _run_once_unlocked(args) -> None:
    resume_run_id = await resolve_resume_run_id(
        resume_requested=args.resume,
        get_incomplete_run=get_resumable_run,
        logger=logger,
    )

    runner = _build_runner(args, resume_run_id)
    await _exit_if_unhealthy(runner, args)

    if args.step:
        try:
            await run_selected_step(runner, args)
        except AIStepSkippedError as exc:
            logger.error("%s", exc)
            sys.exit(1)
        except AnotherRunActiveError as exc:
            logger.warning("%s; step '%s' not run", exc, args.step)
        return

    ran_ingest = False
    failed_commands = 0
    if _is_plain_run(args):
        _ran, ran_ingest, failed_commands = await run_pending_commands(runner, logger)

    if not ran_ingest:
        if args.fresh and not args.dry_run:
            cleared = await clear_incomplete_runs()
            if cleared:
                logger.info(f"Cleared {cleared} incomplete run(s)")
        await runner.run()
    if failed_commands:
        sys.exit(1)


async def _run_continuous_main(args, interval: int) -> None:
    resume_run_id = None
    if getattr(args, "resume", False):
        async with pipeline_run_lock() as held:
            if held:
                resume_run_id = await resolve_resume_run_id(
                    resume_requested=True,
                    get_incomplete_run=get_resumable_run,
                    logger=logger,
                )

    runner = _build_runner(args, resume_run_id)
    await _exit_if_unhealthy(runner, args)
    logger.info(f"Starting continuous pipeline (interval: {interval}s)")
    await run_continuous(runner, interval)


def main():
    config = get_config()
    parser = build_parser(config)

    args = parser.parse_args()

    interval = args.interval or config.pipeline.continuous_interval

    if args.continuous:
        asyncio.run(_run_continuous_main(args, interval))
    else:
        asyncio.run(_run_once(args))


if __name__ == "__main__":
    main()
