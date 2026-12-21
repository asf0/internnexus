"""Focused regression tests for the database I/O remediation."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from pipeline.stages.cleanup.normalizer import _normalize_existing_states
from pipeline.domain import JobSchema
from pipeline.domain.sync_result import SYNC_SOURCES, IngestResult, SourceFetchStats
from pipeline.repositories.job_upsert import build_job_rows, changed_only_job_upsert
from pipeline.stages.ingest.upsert import upsert_jobs
from internnexus_core.text import embedding_input_hash
from pipeline.runtime.orchestrator import PipelineRunner, SyncSafetyAssessment, _assess_sync_safety
from pipeline.runtime import services as runtime_services
from pipeline.stages.ingest.sources.greenhouse import GreenhouseClient


def _job(**overrides) -> JobSchema:
    values = {
        "source": "greenhouse",
        "title": "Software Engineer Intern",
        "company": "Example",
        "location": "Remote",
        "apply_url": "https://example.com/jobs/1",
        "description_text": "A sufficiently long internship description for embedding.",
    }
    values.update(overrides)
    return JobSchema(**values)


def _sync_config():
    return SimpleNamespace(
        min_total_sighting_ratio=0.5,
        min_source_sighting_ratio=0.5,
        min_stale_guard_count=1000,
        min_fetched_to_stale_ratio=0.5,
    )


def test_sync_safety_rejects_incomplete_source_before_mutation() -> None:
    ingest = IngestResult(
        sync_id=uuid4(),
        total_fetched=100,
        source_counts={"greenhouse": 100, "lever": 0, "ashby": 0},
        fetch_error_counts={"greenhouse": 0, "lever": 1, "ashby": 0},
        source_complete={**dict.fromkeys(SYNC_SOURCES, True), "lever": False},
    )

    assessment = _assess_sync_safety(
        ingest,
        source_counts=ingest.source_counts,
        previous_source_counts=None,
        stale_count=10,
        config=_sync_config(),
    )

    assert assessment.safe is False
    assert any("incomplete sources" in reason for reason in assessment.reasons)


def test_sync_safety_accepts_complete_plausible_run() -> None:
    ingest = IngestResult(
        sync_id=uuid4(),
        total_fetched=270_000,
        source_counts={"greenhouse": 90_000, "lever": 90_000, "ashby": 90_000},
        fetch_error_counts={"greenhouse": 0, "lever": 0, "ashby": 0},
        source_complete=dict.fromkeys(SYNC_SOURCES, True),
    )

    assessment = _assess_sync_safety(
        ingest,
        source_counts=ingest.source_counts,
        previous_source_counts={"greenhouse": 91_000, "lever": 89_000, "ashby": 90_000},
        stale_count=1_500,
        config=_sync_config(),
    )

    assert assessment.safe is True
    assert assessment.reasons == ()


@pytest.mark.asyncio
async def test_finalize_sync_uses_run_scoped_session_for_sightings() -> None:
    ingest = IngestResult.empty(uuid4())
    run_session = object()
    observed: dict[str, object] = {}

    class _State:
        session = run_session

        async def mark_step_complete(self, *_args, **_kwargs):
            return None

    runner = PipelineRunner()

    async def assess(received, session=None):
        observed["assess_session"] = session
        return SyncSafetyAssessment(
            safe=False,
            reasons=("test stop",),
            stale_count=0,
            source_counts={"greenhouse": 0, "lever": 0, "ashby": 0},
            previous_source_counts=None,
        )

    async def cleanup(sync_id, session=None):
        observed["cleanup_session"] = session
        observed["sync_id"] = sync_id

    runner.assess_sync = assess
    runner.cleanup_sync_sightings = cleanup

    assert await runner.finalize_sync(_State(), ingest) == 0
    assert observed == {
        "assess_session": run_session,
        "cleanup_session": run_session,
        "sync_id": ingest.sync_id,
    }


def test_sync_safety_rejects_large_per_source_drop() -> None:
    ingest = IngestResult(
        sync_id=uuid4(),
        total_fetched=190_000,
        source_counts={"greenhouse": 10_000, "lever": 90_000, "ashby": 90_000},
        fetch_error_counts={"greenhouse": 0, "lever": 0, "ashby": 0},
        source_complete=dict.fromkeys(SYNC_SOURCES, True),
    )

    assessment = _assess_sync_safety(
        ingest,
        source_counts=ingest.source_counts,
        previous_source_counts={"greenhouse": 90_000, "lever": 90_000, "ashby": 90_000},
        stale_count=80_000,
        config=_sync_config(),
    )

    assert assessment.safe is False
    assert any("greenhouse sightings" in reason for reason in assessment.reasons)


@pytest.mark.asyncio
async def test_standalone_ingest_uses_explicit_context_and_cleans_sightings(
    monkeypatch,
) -> None:
    ingest = IngestResult.empty(uuid4())
    cleaned = []

    @asynccontextmanager
    async def _lock():
        yield

    class _Runner:
        dry_run = False

        async def step_ingest(self, state):
            assert state is None
            return ingest

        async def cleanup_sync_sightings(self, sync_id):
            cleaned.append(sync_id)

    monkeypatch.setattr(runtime_services, "job_sync_lock", _lock)
    await runtime_services.run_selected_step(
        _Runner(),
        SimpleNamespace(step="ingest", delete_inactive=False, test=False, limit=None),
    )

    assert cleaned == [ingest.sync_id]


@pytest.mark.asyncio
async def test_standalone_delete_without_synchronization_context_is_rejected(
    monkeypatch,
) -> None:
    @asynccontextmanager
    async def _lock():
        yield

    monkeypatch.setattr(runtime_services, "job_sync_lock", _lock)
    with pytest.raises(ValueError, match="requires run-scoped sightings"):
        await runtime_services.run_selected_step(
            SimpleNamespace(),
            SimpleNamespace(
                step="delete_inactive",
                delete_inactive=False,
                test=False,
                limit=None,
            ),
        )


def _bootstrap_ingest(**overrides) -> IngestResult:
    values = dict(
        sync_id=uuid4(),
        total_fetched=281_000,
        source_counts={"greenhouse": 162_000, "lever": 70_000, "ashby": 49_000},
        fetch_error_counts={"greenhouse": 550, "lever": 134, "ashby": 242},
        source_complete={"greenhouse": False, "lever": False, "ashby": False},
        snapshot_bootstrap=True,
        configured_sources=("greenhouse", "lever", "ashby"),
    )
    values.update(overrides)
    return IngestResult(**values)


def _assessment_for(ingest: IngestResult, *, previous=None, stale=453_000) -> SyncSafetyAssessment:
    return _assess_sync_safety(
        ingest,
        source_counts=ingest.source_counts,
        previous_source_counts=previous,
        stale_count=stale,
        config=_sync_config(),
    )


from pipeline.runtime.orchestrator.sync_safety import bootstrap_handover_blockers  # noqa: E402


def _blockers(ingest, assessment, coverage=0.8):
    return bootstrap_handover_blockers(ingest, assessment, min_board_coverage=coverage)


def test_production_shape_may_hand_over() -> None:
    # Every source has failed boards, there is no previous complete run, and
    # the legacy backlog makes the seen-to-stale ratio fail: none of that blocks.
    ingest = _bootstrap_ingest(boards_fetched=10_182, boards_incomplete=926)
    assessment = _assessment_for(ingest, previous=None, stale=600_000)

    assert assessment.safe is False
    assert any("sighting/stale ratio" in reason for reason in assessment.reasons)
    assert _blockers(ingest, assessment) == []


def test_volume_drop_blocks_hand_over() -> None:
    ingest = _bootstrap_ingest(
        source_counts={"greenhouse": 1_000, "lever": 70_000, "ashby": 49_000}, boards_fetched=100, boards_incomplete=0
    )
    assessment = _assessment_for(ingest, previous={"greenhouse": 162_000, "lever": 70_000, "ashby": 49_000})

    assert any("greenhouse sightings" in blocker for blocker in _blockers(ingest, assessment))


def test_empty_source_blocks_hand_over() -> None:
    ingest = _bootstrap_ingest(
        source_counts={"greenhouse": 162_000, "lever": 70_000, "ashby": 0}, boards_fetched=100, boards_incomplete=5
    )

    assert _blockers(ingest, _assessment_for(ingest)) == ["no jobs fetched from: ashby"]


def test_low_board_coverage_blocks_hand_over() -> None:
    ingest = _bootstrap_ingest(boards_fetched=100, boards_incomplete=30)

    assert _blockers(ingest, _assessment_for(ingest)) == ["board coverage 70.0% below 80%"]


def _finalize_runner(assessment: SyncSafetyAssessment, calls: list[str]) -> PipelineRunner:
    runner = PipelineRunner()

    async def assess(_ingest, session=None):
        return assessment

    async def cleanup(_sync_id, session=None):
        calls.append("cleanup_sightings")

    async def mark_stale(_state, _sync_id):
        calls.append("global_mark_stale")
        return 0

    async def mark_bootstrap(_session):
        calls.append("bootstrap_complete")

    runner.assess_sync = assess
    runner.cleanup_sync_sightings = cleanup
    runner.step_mark_stale_jobs = mark_stale
    runner._mark_bootstrap_complete = mark_bootstrap
    return runner


@pytest.mark.asyncio
async def test_bootstrap_completes_without_global_mark_stale_when_only_sources_are_incomplete() -> None:
    ingest = _bootstrap_ingest(boards_fetched=10_182, boards_incomplete=926)
    calls: list[str] = []
    runner = _finalize_runner(_assessment_for(ingest), calls)

    assert await runner.finalize_sync(None, ingest) == 0
    assert calls == ["cleanup_sightings", "bootstrap_complete"]
    assert runner.results["bootstrap_completed"] is True


@pytest.mark.asyncio
async def test_bootstrap_stays_open_when_volume_checks_fail() -> None:
    ingest = _bootstrap_ingest(
        source_counts={"greenhouse": 1_000, "lever": 70_000, "ashby": 49_000}, boards_fetched=100, boards_incomplete=0
    )
    calls: list[str] = []
    runner = _finalize_runner(
        _assessment_for(ingest, previous={"greenhouse": 162_000, "lever": 70_000, "ashby": 49_000}), calls
    )

    assert await runner.finalize_sync(None, ingest) == 0
    assert calls == ["cleanup_sightings"]
    assert "bootstrap_completed" not in runner.results
    assert runner.results["bootstrap_blockers"]


@pytest.mark.asyncio
async def test_snapshot_mode_never_reaches_the_bootstrap_shortcut() -> None:
    ingest = _bootstrap_ingest(snapshot_bootstrap=False, snapshot_mode=True, jobs_deactivated=5)
    calls: list[str] = []
    runner = _finalize_runner(_assessment_for(ingest), calls)

    assert await runner.finalize_sync(None, ingest) == 5
    # No bootstrap/global mark-stale, but history is still pruned (no sync_id: no sightings of its own).
    assert calls == ["cleanup_sightings"]


@pytest.mark.asyncio
async def test_snapshot_mode_prune_failure_does_not_fail_the_run() -> None:
    ingest = _bootstrap_ingest(snapshot_bootstrap=False, snapshot_mode=True, jobs_deactivated=5)
    runner = _finalize_runner(_assessment_for(ingest), [])

    async def boom(_sync_id, session=None):
        raise RuntimeError("db hiccup")

    runner.cleanup_sync_sightings = boom

    assert await runner.finalize_sync(None, ingest) == 5


@pytest.mark.asyncio
async def test_cleanup_prunes_in_snapshot_mode_and_skips_sighting_delete_without_sync_id(monkeypatch) -> None:
    from pipeline.runtime.orchestrator import sync_safety

    calls: list[str] = []

    async def _delete(_s, _id):
        calls.append("delete_sightings")
        return 0

    async def _prune_sightings(*_a, **_k):
        calls.append("prune_sightings")
        return 0

    async def _prune_runs(*_a, **_k):
        calls.append("prune_runs")
        return 0

    monkeypatch.setattr(sync_safety, "delete_sightings", _delete)
    monkeypatch.setattr(sync_safety, "prune_abandoned_sightings", _prune_sightings)
    monkeypatch.setattr(sync_safety, "prune_expired_pipeline_runs", _prune_runs)

    await PipelineRunner().cleanup_sync_sightings(None, session=object())

    assert calls == ["prune_sightings", "prune_runs"]


@pytest.mark.asyncio
async def test_dry_run_cleanup_deletes_and_prunes_nothing(monkeypatch) -> None:
    from pipeline.runtime.orchestrator import sync_safety

    async def _forbidden(*_a, **_k):
        raise AssertionError("a dry run must not write or delete")

    for name in ("delete_sightings", "prune_abandoned_sightings", "prune_expired_pipeline_runs"):
        monkeypatch.setattr(sync_safety, name, _forbidden)

    runner = PipelineRunner(dry_run=True)
    await runner.cleanup_sync_sightings(uuid4(), session=object())
    await runner.cleanup_sync_sightings(None, session=object())


class _SweepSession:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return None


def _sweep_runner(monkeypatch, *, bootstrapped: bool, calls: list[dict], deactivated: int = 3):
    import pipeline.runtime.orchestrator.sync_safety as sync_safety_module
    from pipeline.repositories.orphan_sweep import SweepResult

    async def _is_bootstrapped(_session):
        return bootstrapped

    async def _sweep(_session, **kwargs):
        calls.append(kwargs)
        return SweepResult(active_jobs=100, orphans_found=deactivated, jobs_deactivated=deactivated)

    monkeypatch.setattr(sync_safety_module, "AsyncSessionLocal", _SweepSession)
    monkeypatch.setattr(sync_safety_module, "is_bootstrap_complete", _is_bootstrapped)
    monkeypatch.setattr(sync_safety_module, "sweep_orphaned_jobs", _sweep)
    return PipelineRunner()


@pytest.mark.asyncio
async def test_sweep_waits_for_bootstrap(monkeypatch) -> None:
    calls: list[dict] = []
    runner = _sweep_runner(monkeypatch, bootstrapped=False, calls=calls)

    result = await runner.sweep_orphans(None)

    assert result.skipped_reason == "bootstrap_incomplete"
    assert calls == []


@pytest.mark.asyncio
async def test_sweep_runs_right_after_bootstrap_completes_this_run(monkeypatch) -> None:
    calls: list[dict] = []
    runner = _sweep_runner(monkeypatch, bootstrapped=False, calls=calls)
    runner.results["bootstrap_completed"] = True

    await runner.sweep_orphans(None)

    assert len(calls) == 1
    assert calls[0]["board_stale_days"] == runner.config.sync.board_stale_days
    assert calls[0]["board_stale_runs"] == runner.config.sync.board_stale_runs
    assert calls[0]["board_refresh_days"] == runner.config.ingest.slowest_board_refresh_days == 10
    assert calls[0]["max_ratio"] == runner.config.sync.max_sweep_ratio
    assert calls[0]["allow_large"] is False
    assert runner.results["orphans_swept"] == 3


@pytest.mark.asyncio
async def test_allow_large_sweep_is_one_shot(monkeypatch) -> None:
    calls: list[dict] = []
    runner = _sweep_runner(monkeypatch, bootstrapped=True, calls=calls)
    runner.allow_large_sweep = True

    await runner.sweep_orphans(None)
    await runner.sweep_orphans(None)

    assert [call["allow_large"] for call in calls] == [True, False]


@pytest.mark.asyncio
async def test_sweep_can_be_disabled(monkeypatch) -> None:
    calls: list[dict] = []
    runner = _sweep_runner(monkeypatch, bootstrapped=True, calls=calls)
    runner.config = runner.config.model_copy(
        update={"sync": runner.config.sync.model_copy(update={"sweep_enabled": False})}
    )

    result = await runner.sweep_orphans(None)

    assert result.skipped_reason == "disabled"
    assert calls == []


def test_cli_passes_allow_large_sweep() -> None:
    from pipeline.cli import run_pipeline
    from pipeline.cli.args import build_parser

    args = build_parser(PipelineRunner().config).parse_args(["--allow-large-sweep"])
    runner = run_pipeline._build_runner(args, None)

    assert runner.allow_large_sweep is True
    assert run_pipeline._build_runner(build_parser(runner.config).parse_args([]), None).allow_large_sweep is False


@pytest.mark.asyncio
async def test_sweep_failure_does_not_abort_the_run(monkeypatch) -> None:
    import pipeline.runtime.orchestrator.sync_safety as sync_safety_module

    calls: list[dict] = []
    runner = _sweep_runner(monkeypatch, bootstrapped=True, calls=calls)

    async def _boom(_session, **_kwargs):
        raise RuntimeError("db went away")

    monkeypatch.setattr(sync_safety_module, "sweep_orphaned_jobs", _boom)

    result = await runner.sweep_orphans(None)

    assert result.skipped_reason == "error: db went away"
    assert runner.results["sweep_skipped_reason"] == "error: db went away"


@pytest.mark.asyncio
async def test_allow_large_sweep_is_consumed_even_when_nothing_is_deactivated(monkeypatch) -> None:
    calls: list[dict] = []
    runner = _sweep_runner(monkeypatch, bootstrapped=True, calls=calls, deactivated=0)
    runner.allow_large_sweep = True

    await runner.sweep_orphans(None)

    assert runner.allow_large_sweep is False


@pytest.mark.asyncio
async def test_dry_run_or_failed_sweep_keeps_allow_large_sweep(monkeypatch) -> None:
    import pipeline.runtime.orchestrator.sync_safety as sync_safety_module

    calls: list[dict] = []
    runner = _sweep_runner(monkeypatch, bootstrapped=True, calls=calls)
    runner.allow_large_sweep = True
    runner.dry_run = True
    await runner.sweep_orphans(None)
    assert runner.allow_large_sweep is True

    runner.dry_run = False

    async def _boom(_session, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(sync_safety_module, "sweep_orphaned_jobs", _boom)
    await runner.sweep_orphans(None)
    assert runner.allow_large_sweep is True


def _configured_blockers(**overrides) -> list[str]:
    ingest = _bootstrap_ingest(boards_fetched=1000, boards_incomplete=0, **overrides)
    assessment = SyncSafetyAssessment(
        safe=False,
        reasons=(),
        stale_count=0,
        source_counts=ingest.source_counts,
        previous_source_counts=None,
    )
    return bootstrap_handover_blockers(ingest, assessment, min_board_coverage=0.8)


def test_unconfigured_source_does_not_block_hand_over() -> None:
    assert _configured_blockers() == []


def test_configured_source_without_jobs_blocks_hand_over() -> None:
    assert _configured_blockers(configured_sources=("greenhouse", "lever", "ashby", "workable")) == [
        "no jobs fetched from: workable"
    ]


def test_context_without_configured_sources_stays_strict() -> None:
    assert _configured_blockers(configured_sources=None) == [
        "no jobs fetched from: " + ", ".join(sorted(set(SYNC_SOURCES) - {"greenhouse", "lever", "ashby"}))
    ]
