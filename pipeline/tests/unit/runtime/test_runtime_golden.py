"""Golden fixture tests for runtime/runner.py and runtime/state.py behavior.

Locks current observable behavior so every later PR in the runtime-repositories
refactor series can verify behavior preservation.

Covers:
 - _assess_sync_safety over ~12 representative inputs
 - PipelineStateManager state transitions (mocked AsyncSessionLocal)
"""

from __future__ import annotations

import json
import operator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.sql.dml import Update

from pipeline.domain.sync_result import SYNC_SOURCES, IngestResult
from pipeline.infra.models import PipelineRunStatus
from pipeline.infra.pipeline_config import SyncConfig
from pipeline.runtime.orchestrator import (
    PipelineRunner,
    _assess_sync_safety,
)
from pipeline.runtime.step_order import get_resume_step
from pipeline.runtime.state import PipelineStateManager, clear_incomplete_runs


pytestmark = pytest.mark.usefixtures("no_orphan_sweep")


# -- Helpers --


def _ingest_partial(complete_sources: set[str] | None = None) -> IngestResult:
    if complete_sources is None:
        complete_sources = {"greenhouse"}
    return IngestResult(
        sync_id=uuid4(),
        total_fetched=100,
        source_counts={"greenhouse": 100, "lever": 0, "ashby": 0},
        fetch_error_counts={"greenhouse": 0, "lever": 0, "ashby": 0},
        source_complete={source: source in complete_sources for source in SYNC_SOURCES},
    )


def _default_sync_config() -> SyncConfig:
    return SyncConfig()


# -- PipelineRunner sequencing --


@pytest.mark.asyncio
async def test_pipeline_runner_preserves_step_sequence(monkeypatch, make_ingest_result) -> None:
    import pipeline.runtime.orchestrator.runner as runner_module

    calls: list[str] = []

    async def _no_incomplete_run():
        return None

    @asynccontextmanager
    async def _no_lock():
        calls.append("lock_enter")
        yield
        calls.append("lock_exit")

    async def _cleanup_resources(_label):
        return None

    runner = PipelineRunner(
        dry_run=True,
        sync_lock_factory=_no_lock,
        get_incomplete_run_func=_no_incomplete_run,
    )

    async def _ingest_step(_state):
        calls.append("ingest")
        return make_ingest_result(total=4)

    async def _finalize(_state, _ingest_result):
        calls.append("finalize_sync")
        return 2

    async def _cleanup(_state, **_kwargs):
        calls.append("cleanup")
        return 5

    async def _classify(_state, **_kwargs):
        calls.append("classify")
        return 6, 1

    async def _embed(_state):
        calls.append("embed")
        return 7, 1

    runner.step_ingest = _ingest_step
    runner.finalize_sync = _finalize
    runner.step_cleanup = _cleanup
    runner.step_classify = _classify
    runner.step_embed = _embed
    monkeypatch.setattr(runner_module, "job_sync_lock", _no_lock)
    monkeypatch.setattr(runner_module, "cleanup_step_resources", _cleanup_resources)

    result = await runner.run()

    assert calls == [
        "lock_enter",
        "ingest",
        "finalize_sync",
        "lock_exit",
        "cleanup",
        "embed",
        "classify",
    ]
    assert result["jobs_fetched"] == 4
    assert result["jobs_marked_inactive"] == 2


# -- _assess_sync_safety tests --


class TestAssessSyncSafety:
    """Golden tests for _assess_sync_safety covering safe/unsafe/boundary inputs."""

    def test_safe_when_all_complete_and_good_ratios(self, make_ingest_result) -> None:
        ingest = make_ingest_result(total=500)
        assessment = _assess_sync_safety(
            ingest,
            source_counts={"greenhouse": 500, "lever": 0, "ashby": 0},
            previous_source_counts=None,
            stale_count=0,
            config=_default_sync_config(),
        )
        assert assessment.safe is True
        assert assessment.reasons == ()

    def test_unsafe_incomplete_source(self) -> None:
        ingest = _ingest_partial(complete_sources=set(SYNC_SOURCES) - {"lever"})
        assessment = _assess_sync_safety(
            ingest,
            source_counts={"greenhouse": 100, "lever": 0, "ashby": 0},
            previous_source_counts=None,
            stale_count=0,
            config=_default_sync_config(),
        )
        assert assessment.safe is False
        assert any("incomplete sources" in r for r in assessment.reasons)

    def test_unsafe_zero_persisted_sightings(self, make_ingest_result) -> None:
        ingest = make_ingest_result(total=0)
        assessment = _assess_sync_safety(
            ingest,
            source_counts={"greenhouse": 0, "lever": 0, "ashby": 0},
            previous_source_counts=None,
            stale_count=0,
            config=_default_sync_config(),
        )
        assert assessment.safe is False
        assert any("no persisted sightings" in r for r in assessment.reasons)

    def test_unsafe_total_drop_below_ratio(self, make_ingest_result) -> None:
        ingest = make_ingest_result(total=100)
        assessment = _assess_sync_safety(
            ingest,
            source_counts={"greenhouse": 100, "lever": 0, "ashby": 0},
            previous_source_counts={"greenhouse": 1000, "lever": 0, "ashby": 0},
            stale_count=0,
            config=_default_sync_config(),
        )
        assert assessment.safe is False
        assert any("total sightings" in r for r in assessment.reasons)

    def test_unsafe_per_source_drop(self, make_ingest_result) -> None:
        ingest = make_ingest_result(total=500)
        assessment = _assess_sync_safety(
            ingest,
            source_counts={"greenhouse": 500, "lever": 10, "ashby": 0},
            previous_source_counts={"greenhouse": 500, "lever": 200, "ashby": 0},
            stale_count=0,
            config=_default_sync_config(),
        )
        assert assessment.safe is False
        assert any("lever sightings" in r for r in assessment.reasons)

    def test_unsafe_stale_ratio_too_low(self, make_ingest_result) -> None:
        ingest = make_ingest_result(total=50)
        config = _default_sync_config()
        assessment = _assess_sync_safety(
            ingest,
            source_counts={"greenhouse": 50, "lever": 0, "ashby": 0},
            previous_source_counts=None,
            stale_count=config.min_stale_guard_count,
            config=config,
        )
        assert assessment.safe is False
        assert any("sighting/stale ratio" in r for r in assessment.reasons)

    def test_safe_at_exact_boundary_ratio(self, make_ingest_result) -> None:
        """At exactly 50% of previous, should be safe (>= threshold)."""
        ingest = make_ingest_result(total=500)
        assessment = _assess_sync_safety(
            ingest,
            source_counts={"greenhouse": 500, "lever": 0, "ashby": 0},
            previous_source_counts={"greenhouse": 1000, "lever": 0, "ashby": 0},
            stale_count=0,
            config=_default_sync_config(),
        )
        assert assessment.safe is True

    def test_multiple_reasons_collected(self) -> None:
        ingest = _ingest_partial(complete_sources={"greenhouse"})
        assessment = _assess_sync_safety(
            ingest,
            source_counts={"greenhouse": 0, "lever": 0, "ashby": 0},
            previous_source_counts={"greenhouse": 1000, "lever": 0, "ashby": 0},
            stale_count=0,
            config=_default_sync_config(),
        )
        assert assessment.safe is False
        assert len(assessment.reasons) >= 2

    def test_custom_config_thresholds_apply(self, make_ingest_result) -> None:
        """Custom SyncConfig values should be respected."""
        ingest = make_ingest_result(total=500)
        config = SyncConfig(min_total_sighting_ratio=0.9, min_source_sighting_ratio=0.9)
        assessment = _assess_sync_safety(
            ingest,
            source_counts={"greenhouse": 500, "lever": 0, "ashby": 0},
            previous_source_counts={"greenhouse": 1000, "lever": 0, "ashby": 0},
            stale_count=0,
            config=config,
        )
        assert assessment.safe is False
        assert any("total sightings" in r for r in assessment.reasons)

    def test_stale_below_guard_skips_ratio_check(self, make_ingest_result) -> None:
        """When stale < min_stale_guard_count, stale ratio is not checked."""
        ingest = make_ingest_result(total=1)
        assessment = _assess_sync_safety(
            ingest,
            source_counts={"greenhouse": 1, "lever": 0, "ashby": 0},
            previous_source_counts=None,
            stale_count=999,  # below default min_stale_guard_count=1000
            config=_default_sync_config(),
        )
        assert assessment.safe is True


# -- PipelineStateManager tests --


class _TransitionSession:
    """In-memory session that applies PipelineRun UPDATE statements."""

    def __init__(self, runs=None):
        self.runs = {run.id: run for run in (runs or [])}
        self.commits = 0
        self.executes = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    async def get(self, _model, run_id):
        return self.runs.get(run_id)

    def add(self, run):
        if run.id is None:
            run.id = uuid4()
        self.runs[run.id] = run

    async def flush(self):
        return None

    async def commit(self):
        self.commits += 1

    async def execute(self, statement):
        self.executes += 1
        assert isinstance(statement, Update), f"Expected Update statement, got {type(statement)!r}"
        criteria = list(getattr(statement, "_where_criteria", ()))
        targets = list(self.runs.values())
        for criterion in criteria:
            assert getattr(criterion, "operator", None) is operator.eq, f"Unexpected operator on {criterion}"
            key = getattr(getattr(criterion, "left", None), "key", None)
            value = getattr(getattr(criterion, "right", None), "value", None)
            if key == "id":
                targets = [run for run in targets if run.id == value]
            elif key == "status":
                targets = [run for run in targets if run.status == value]
            else:
                raise AssertionError(f"Unrecognized WHERE column: {key!r}")

        values = {column.key: bind.value for column, bind in getattr(statement, "_values", {}).items()}
        for run in targets:
            for key, value in values.items():
                setattr(run, key, value)

        return SimpleNamespace(
            scalar_one_or_none=lambda: targets[0] if targets else None,
            fetchall=lambda: [(run.id,) for run in targets],
        )


class TestPipelineStateManager:
    """Golden tests for PipelineStateManager state transitions."""

    def test_get_resume_step_from_none(self) -> None:
        from pipeline.runtime.step_order import PIPELINE_STEPS

        assert get_resume_step(None) == PIPELINE_STEPS[0]

    def test_get_resume_step_after_ingest(self) -> None:
        assert get_resume_step("ingest") == "delete_inactive"

    def test_get_resume_step_for_legacy_sync_inactive(self) -> None:
        assert get_resume_step("sync_inactive") == "ingest"

    def test_get_resume_step_after_last_step(self) -> None:
        from pipeline.runtime.step_order import PIPELINE_STEPS

        assert get_resume_step(PIPELINE_STEPS[-1]) is None

    def test_get_resume_step_unknown_step(self) -> None:
        assert get_resume_step("nonexistent_step") is None

    def test_require_session_raises_when_not_initialized(self) -> None:
        manager = PipelineStateManager()
        with pytest.raises(RuntimeError, match="session not initialized"):
            manager._require_session()

    @pytest.mark.asyncio
    async def test_context_manager_enters_and_exits_session(self, monkeypatch) -> None:
        """Verify the async context manager protocol."""
        import pipeline.runtime.state as state_module

        manager = PipelineStateManager()
        assert manager._session is None
        fake = _TransitionSession()
        monkeypatch.setattr(state_module, "AsyncSessionLocal", lambda: fake)

        async with manager:
            assert manager._session is fake
        assert manager._session is None

    @pytest.mark.asyncio
    async def test_resuming_a_running_run_ends_the_read_transaction(self) -> None:
        """A plain resume must not leave the state session holding a DB connection."""
        run = _persisted_run(status=PipelineRunStatus.running)
        fake = _TransitionSession([run])
        manager = PipelineStateManager(run.id)
        manager._session = fake

        assert await manager.start_run() == run.id
        assert fake.commits == 1

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("method", "args"),
        [
            ("mark_step_complete", ("ingest",)),
            ("mark_completed", ()),
            ("mark_failed", (RuntimeError("boom"), "ingest")),
        ],
    )
    async def test_mark_methods_are_noops_without_run_id(self, method: str, args: tuple) -> None:
        """Marking progress/completion/failure without a run_id never touches the DB."""
        unattached = PipelineStateManager()
        await getattr(unattached, method)(*args)

        spy = _TransitionSession()
        attached = PipelineStateManager()
        attached._session = spy
        await getattr(attached, method)(*args)
        assert spy.executes == 0
        assert spy.commits == 0


def _persisted_run(*, status=PipelineRunStatus.running, step_completed=None, results=None):
    return SimpleNamespace(
        id=uuid4(),
        status=status,
        step_completed=step_completed,
        results=results,
        error_message=None,
        error_step=None,
        completed_at=None,
        started_at=None,
    )


@pytest.mark.asyncio
async def test_state_new_run_to_completed_transition() -> None:
    session = _TransitionSession()
    manager = PipelineStateManager()
    manager._session = session

    run_id = await manager.start_run()
    await manager.mark_step_complete("ingest", {"jobs_fetched": 12})
    await manager.mark_completed({"jobs_fetched": 12})

    run = session.runs[run_id]
    assert run.status == PipelineRunStatus.completed
    assert json.loads(run.results) == {"jobs_fetched": 12}
    assert run.completed_at is not None


@pytest.mark.asyncio
async def test_state_new_run_to_failed_transition() -> None:
    session = _TransitionSession()
    manager = PipelineStateManager()
    manager._session = session

    run_id = await manager.start_run()
    await manager.mark_failed(RuntimeError("ingest failed"), "ingest")

    run = session.runs[run_id]
    assert run.status == PipelineRunStatus.failed
    assert run.error_message == "ingest failed"
    assert run.error_step == "ingest"


@pytest.mark.asyncio
async def test_state_resume_failed_run_to_completed_transition() -> None:
    run = _persisted_run(
        status=PipelineRunStatus.failed,
        step_completed="ingest",
    )
    run.error_message = "old failure"
    run.error_step = "ingest"
    session = _TransitionSession([run])
    manager = PipelineStateManager(run.id)
    manager._session = session

    assert await manager.start_run() == run.id
    assert run.status == PipelineRunStatus.running
    assert run.error_message is None
    assert run.error_step is None

    await manager.mark_completed({"resumed": True})
    assert run.status == PipelineRunStatus.completed
    assert json.loads(run.results) == {"resumed": True}


@pytest.mark.asyncio
async def test_state_mark_completed_merges_persisted_step_metadata() -> None:
    run = _persisted_run(
        status=PipelineRunStatus.failed,
        step_completed="delete_inactive",
        results=json.dumps({"bootstrap_completed": True, "sync_skipped_reasons": ["guard"]}),
    )
    session = _TransitionSession([run])
    manager = PipelineStateManager(run.id)
    manager._session = session

    await manager.start_run()
    await manager.mark_completed({"jobs_classified": 5})

    assert run.status == PipelineRunStatus.completed
    assert json.loads(run.results) == {
        "bootstrap_completed": True,
        "sync_skipped_reasons": ["guard"],
        "jobs_classified": 5,
    }


@pytest.mark.asyncio
async def test_state_resume_failed_run_can_fail_at_different_step() -> None:
    run = _persisted_run(
        status=PipelineRunStatus.failed,
        step_completed="ingest",
    )
    session = _TransitionSession([run])
    manager = PipelineStateManager(run.id)
    manager._session = session

    await manager.start_run()
    await manager.mark_failed(RuntimeError("classifier failed"), "classify")

    assert run.status == PipelineRunStatus.failed
    assert run.error_step == "classify"
    assert run.error_message == "classifier failed"


@pytest.mark.asyncio
async def test_state_step_results_merge_with_persisted_results() -> None:
    run = _persisted_run(results=json.dumps({"jobs_fetched": 10}))
    session = _TransitionSession([run])
    manager = PipelineStateManager(run.id)
    manager._session = session

    await manager.mark_step_complete("cleanup", {"locations_cleaned": 4})

    assert run.step_completed == "cleanup"
    assert json.loads(run.results) == {
        "jobs_fetched": 10,
        "locations_cleaned": 4,
    }


@pytest.mark.asyncio
async def test_clear_incomplete_runs_only_fails_running_runs(monkeypatch) -> None:
    import pipeline.runtime.state as state_module

    running = _persisted_run(status=PipelineRunStatus.running)
    failed = _persisted_run(status=PipelineRunStatus.failed)
    session = _TransitionSession([running, failed])
    monkeypatch.setattr(state_module, "AsyncSessionLocal", lambda: session)

    count = await clear_incomplete_runs()

    assert count == 1
    assert running.status == PipelineRunStatus.failed
    assert running.error_message == "Cleared by user"
    assert failed.status == PipelineRunStatus.failed
