"""Run-summary and throughput logging."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pipeline.runtime.orchestrator.runner_protocol import RunnerProtocol

    _Base = RunnerProtocol
else:
    _Base = object

logger = logging.getLogger(__name__)


def _log_step_rate(step_name: str, duration_s: float, items: int | None) -> None:
    """Log throughput for count-based steps."""
    if items is None or duration_s <= 0:
        return
    rate = items / duration_s
    logger.info(f"Step '{step_name}' throughput: {rate:.1f} items/sec ({items} items)")


class SummaryMixin(_Base):
    """Human-readable end-of-run reporting."""

    def _log_summary(self, elapsed: float):
        logger.info("=" * 60)
        logger.info(f"PIPELINE COMPLETE - {elapsed:.1f}s ({elapsed / 60:.1f} min)")
        logger.info("=" * 60)
        logger.info("Results:")
        logger.info(f"  Jobs fetched: {self.results['jobs_fetched']}")
        logger.info(f"  Locations cleaned: {self.results['locations_cleaned']}")
        logger.info(f"  Jobs classified: {self.results['jobs_classified']}")
        if self.results.get("jobs_classified_locally"):
            logger.info(f"  Jobs classified locally: {self.results['jobs_classified_locally']}")
        logger.info(f"  Classification errors: {self.results['classification_errors']}")
        logger.info(f"  Embeddings generated: {self.results['embeddings_success']}")
        logger.info(f"  Embedding errors: {self.results['embeddings_errors']}")
        logger.info(f"  Jobs marked inactive: {self.results['jobs_marked_inactive']}")
        logger.info(f"  Boards retired (stale): {self.results.get('boards_retired', 0)}")
        logger.info(f"  Orphaned jobs deactivated: {self.results.get('orphans_swept', 0)}")
        if self.results.get("sweep_skipped_reason"):
            logger.warning(f"  Orphan sweep skipped: {self.results['sweep_skipped_reason']}")
        skipped = self.results.get("ai_steps_skipped")
        if skipped:
            logger.warning(f"  Skipped (AI endpoint unreachable): {', '.join(skipped)}")
        logger.info("-" * 60)
        logger.info("Step timings:")
        for step, duration in self.step_times.items():
            logger.info(f"  {step}: {duration:.1f}s")
        logger.info("=" * 60)
