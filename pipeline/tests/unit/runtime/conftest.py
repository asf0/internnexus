"""Shared helpers for runtime unit tests."""

from __future__ import annotations

from uuid import uuid4

import pytest

from pipeline.domain.sync_result import SYNC_SOURCES, IngestResult


@pytest.fixture
def no_orphan_sweep(monkeypatch: pytest.MonkeyPatch) -> None:
    """Opt-in fixture stubbing PipelineRunner.sweep_orphans (kept non-autouse for test_sync_safety.py)."""
    from pipeline.repositories.orphan_sweep import SweepResult
    from pipeline.runtime.orchestrator import PipelineRunner

    async def _sweep(self, _state):
        return SweepResult(skipped_reason="stubbed")

    monkeypatch.setattr(PipelineRunner, "sweep_orphans", _sweep)


@pytest.fixture
def make_ingest_result():
    """Return a factory for basic IngestResult instances used across runtime tests."""

    def _build(total: int = 0, *, complete: bool = True) -> IngestResult:
        return IngestResult(
            sync_id=uuid4(),
            total_fetched=total,
            source_counts={"greenhouse": total, "lever": 0, "ashby": 0},
            fetch_error_counts={"greenhouse": 0, "lever": 0, "ashby": 0},
            source_complete=dict.fromkeys(SYNC_SOURCES, complete),
        )

    return _build
