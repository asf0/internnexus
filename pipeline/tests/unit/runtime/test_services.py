"""Admin command options, resume bounding and one-shot command claiming."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from pipeline.runtime import commands, services

_LOG = SimpleNamespace(
    info=lambda *a, **k: None,
    warning=lambda *a, **k: None,
    error=lambda *a, **k: None,
    exception=lambda *a, **k: None,
)


@pytest.fixture(autouse=True)
def _lease_config(monkeypatch):
    monkeypatch.setattr(
        commands, "get_config", lambda: SimpleNamespace(pipeline=SimpleNamespace(command_lease_seconds=3000))
    )


def _command(**overrides):
    fields = dict(id=uuid4(), step=None, dry_run=False, process_all=False, test_mode=False, limit=None, started_at=None)
    return SimpleNamespace(**{**fields, **overrides})


@pytest.mark.asyncio
async def test_command_options_apply_to_that_run_only(monkeypatch) -> None:
    run_id = uuid4()
    seen = {}

    class _Runner:
        dry_run = False
        process_all = False
        test_mode = False
        limit = None
        resume_run_id = None
        run_id = None

        async def run(self):
            seen.update(dry_run=self.dry_run, process_all=self.process_all, test_mode=self.test_mode, limit=self.limit)
            self.run_id = run_id
            return {"ok": True}

    completed = AsyncMock()
    monkeypatch.setattr(services, "mark_command_completed", completed)
    runner = _Runner()

    await services.run_pipeline_command(runner, _command(dry_run=True, process_all=True, test_mode=True, limit=5), _LOG)

    assert seen == {"dry_run": True, "process_all": True, "test_mode": True, "limit": 5}
    # restored: later scheduled runs are not dry runs
    assert (runner.dry_run, runner.process_all, runner.test_mode, runner.limit) == (False, False, False, None)
    assert completed.await_args.args[2] == run_id


@pytest.mark.asyncio
async def test_failed_command_records_run_id_and_restores_options(monkeypatch) -> None:
    run_id = uuid4()

    class _Runner:
        dry_run = False
        process_all = False
        test_mode = False
        limit = None
        resume_run_id = None
        run_id = None

        async def run(self):
            self.run_id = run_id
            raise RuntimeError("boom")

    failed = AsyncMock()
    monkeypatch.setattr(services, "mark_command_failed", failed)
    runner = _Runner()

    with pytest.raises(RuntimeError):
        await services.run_pipeline_command(runner, _command(dry_run=True), _LOG)

    assert failed.await_args.args[2] == run_id
    assert runner.dry_run is False


@pytest.mark.asyncio
async def test_later_full_runs_merge_into_an_earlier_succeeded_full_run(monkeypatch) -> None:
    queue = [
        _command(step="embed"),
        _command(step=None),
        _command(step=None),
        _command(step="classify"),
        _command(dry_run=True),
    ]
    merged = []

    async def _claim():
        return queue.pop(0) if queue else None

    ran = []

    async def _run(runner, command, _logger):
        ran.append((command.step, command.dry_run))
        runner.last_command_run_id = "run-1"

    async def _completed(command_id, outcome, run_id, claimed_at=None):
        merged.append((outcome["merged"], run_id))

    monkeypatch.setattr(services, "claim_next_pending_command", _claim)
    monkeypatch.setattr(services, "run_pipeline_command", _run)
    monkeypatch.setattr(services, "mark_command_completed", _completed)

    result = await services.run_pending_commands(SimpleNamespace(), _LOG)

    assert result == (5, True, 0)
    assert ran == [("embed", False), (None, False), ("classify", False), (None, True)]
    assert merged == [(True, "run-1")]


@pytest.mark.asyncio
async def test_later_full_run_is_released_not_merged_when_earlier_full_run_failed(monkeypatch) -> None:
    first_full = _command(step=None)
    second_full = _command(step=None, started_at="claim-2")
    queue = [first_full, second_full]
    released = []

    async def _claim():
        return queue.pop(0) if queue else None

    async def _run(runner, _command, _logger):
        runner.last_command_run_id = "failed-run-1"
        raise RuntimeError("boom")

    completed = AsyncMock(side_effect=AssertionError("must not mark second full run completed"))
    monkeypatch.setattr(services, "claim_next_pending_command", _claim)
    monkeypatch.setattr(services, "run_pipeline_command", _run)
    monkeypatch.setattr(services, "mark_command_completed", completed)
    monkeypatch.setattr(services, "release_command", AsyncMock(side_effect=lambda cid, cat=None: released.append((cid, cat))))

    result = await services.run_pending_commands(SimpleNamespace(), _LOG)

    assert result == (1, True, 1)
    assert released == [(second_full.id, "claim-2")]
    completed.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("first_opts", "second_opts"),
    [
        ({"process_all": False}, {"process_all": True}),
        ({"test_mode": True}, {"test_mode": False}),
        ({"limit": 10}, {"limit": None}),
        ({"limit": 10}, {"limit": 50}),
    ],
)
async def test_narrower_full_run_does_not_swallow_broader_queued_full_run(
    monkeypatch, first_opts, second_opts
) -> None:
    first_full = _command(step=None, **first_opts)
    second_full = _command(step=None, **second_opts)
    queue = [first_full, second_full]
    released = []

    async def _claim():
        return queue.pop(0) if queue else None

    async def _run(runner, _command, _logger):
        runner.last_command_run_id = "run-1"

    completed = AsyncMock(side_effect=AssertionError("narrower run must not merge broader run"))
    monkeypatch.setattr(services, "claim_next_pending_command", _claim)
    monkeypatch.setattr(services, "run_pipeline_command", _run)
    monkeypatch.setattr(services, "mark_command_completed", completed)
    monkeypatch.setattr(services, "release_command", AsyncMock(side_effect=lambda cid, _cat=None: released.append(cid)))

    result = await services.run_pending_commands(SimpleNamespace(), _LOG)

    assert result == (1, True, 0)
    assert released == [second_full.id]
    completed.assert_not_awaited()


@pytest.mark.asyncio
async def test_full_run_after_an_ingest_step_is_left_pending(monkeypatch) -> None:
    ingest_command = _command(step="ingest")
    full_command = _command(step=None)
    queue = [ingest_command, full_command, _command(step="embed")]
    released = []

    async def _claim():
        return queue.pop(0) if queue else None

    ran = []

    async def _run(_runner, command, _logger):
        ran.append(command.step)

    async def _release(command_id, claimed_at=None):
        released.append(command_id)

    completed = AsyncMock(side_effect=AssertionError("must not be completed as merged"))
    monkeypatch.setattr(services, "claim_next_pending_command", _claim)
    monkeypatch.setattr(services, "run_pipeline_command", _run)
    monkeypatch.setattr(services, "release_command", _release)
    monkeypatch.setattr(services, "mark_command_completed", completed)

    result = await services.run_pending_commands(SimpleNamespace(), _LOG)

    assert result == (1, True, 0)
    assert ran == ["ingest"]
    assert released == [full_command.id]


@pytest.mark.asyncio
async def test_non_ingesting_commands_leave_the_scheduled_run_to_happen(monkeypatch) -> None:
    queue = [_command(step="embed"), _command(dry_run=True)]

    async def _claim():
        return queue.pop(0) if queue else None

    monkeypatch.setattr(services, "claim_next_pending_command", _claim)
    monkeypatch.setattr(services, "run_pipeline_command", AsyncMock())

    assert await services.run_pending_commands(SimpleNamespace(), _LOG) == (2, False, 0)


@pytest.mark.asyncio
async def test_continuous_loop_stops_resuming_a_run_that_keeps_failing(monkeypatch) -> None:
    stuck = SimpleNamespace(id=uuid4())
    resumes: list = []
    sleeps = 0

    class _Runner:
        config = SimpleNamespace(pipeline=SimpleNamespace(backoff_on_error=1, max_backoff_multiplier=1))
        resume_run_id = None

        async def run(self):
            resumes.append(self.resume_run_id)
            raise RuntimeError("EmbeddingAuthError")

    async def _sleep(_seconds):
        nonlocal sleeps
        sleeps += 1
        if sleeps >= services.MAX_CONSECUTIVE_RESUMES + 2:
            raise KeyboardInterrupt

    monkeypatch.setattr(services, "claim_next_pending_command", AsyncMock(return_value=None))
    monkeypatch.setattr(services, "cleanup_resources", AsyncMock())
    monkeypatch.setattr(services.asyncio, "sleep", _sleep)

    # The loop catches KeyboardInterrupt from the run, not from sleep, so stop via sleep.
    with pytest.raises(KeyboardInterrupt):
        await services.run_continuous_loop(
            runner=_Runner(), interval=1, get_incomplete_run=AsyncMock(return_value=stuck), logger=_LOG
        )

    # first run is fresh, then the same failed run is resumed a bounded number of times, then fresh again
    assert resumes[0] is None
    assert resumes[1 : 1 + services.MAX_CONSECUTIVE_RESUMES] == [stuck.id] * services.MAX_CONSECUTIVE_RESUMES
    assert resumes[1 + services.MAX_CONSECUTIVE_RESUMES] is None


@pytest.mark.asyncio
async def test_pending_commands_are_not_claimed_while_another_run_is_live(monkeypatch, busy_run_lock) -> None:
    claim = AsyncMock(side_effect=AssertionError("must not claim"))
    monkeypatch.setattr(services, "claim_next_pending_command", claim)

    assert await services.run_pending_commands(SimpleNamespace(), _LOG) == (0, False, 0)
    claim.assert_not_called()


@pytest.mark.asyncio
async def test_ingesting_command_is_released_not_run_while_another_run_is_live(monkeypatch, busy_run_lock) -> None:
    command = _command(started_at="claim")
    released = AsyncMock()
    completed = AsyncMock(side_effect=AssertionError("must not complete"))
    monkeypatch.setattr(services, "release_command", released)
    monkeypatch.setattr(services, "mark_command_completed", completed)
    runner = SimpleNamespace(run=AsyncMock(side_effect=AssertionError("must not run")))

    await services.run_pipeline_command(runner, command, _LOG)

    released.assert_awaited_once_with(command.id, "claim")


@pytest.mark.asyncio
async def test_non_ingesting_command_runs_without_the_run_lock(monkeypatch, busy_run_lock) -> None:
    ran = []

    async def _step(runner, args):
        ran.append(args.step)

    monkeypatch.setattr(services, "run_selected_step", _step)
    monkeypatch.setattr(services, "mark_command_completed", AsyncMock())
    runner = SimpleNamespace(dry_run=False, run_id=None)

    await services.run_pipeline_command(runner, _command(step="embed"), _LOG)

    assert ran == ["embed"]
    assert busy_run_lock == []


@pytest.mark.asyncio
async def test_ingest_step_refuses_while_another_run_is_live(busy_run_lock) -> None:
    from pipeline.runtime.sync_lock import AnotherRunActiveError

    runner = SimpleNamespace(dry_run=False, step_ingest=AsyncMock(side_effect=AssertionError("must not ingest")))

    with pytest.raises(AnotherRunActiveError):
        await services.run_selected_step(runner, SimpleNamespace(step="ingest", delete_inactive=False))


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_step", ["delete_inactive", "discover", "unknown_step"])
async def test_run_selected_step_rejects_invalid_or_unsupported_steps_before_locks(busy_run_lock, bad_step) -> None:
    runner = SimpleNamespace(dry_run=False)

    with pytest.raises(ValueError):
        await services.run_selected_step(
            runner, SimpleNamespace(step=bad_step, delete_inactive=False, test=False, limit=None)
        )

    assert busy_run_lock == []


@pytest.mark.asyncio
async def test_continuous_loop_marks_stuck_running_row_failed_when_abandoning(monkeypatch) -> None:
    from pipeline.infra.models import PipelineRunStatus

    stuck_id = uuid4()
    stuck_status = PipelineRunStatus.running
    marked_failed: list[tuple] = []
    sleeps = 0

    class _Runner:
        config = SimpleNamespace(pipeline=SimpleNamespace(backoff_on_error=1, max_backoff_multiplier=1))
        resume_run_id = None

        async def run(self):
            raise RuntimeError("stuck in running")

    async def _get_incomplete():
        if stuck_status == PipelineRunStatus.running:
            return SimpleNamespace(id=stuck_id, status=stuck_status)
        return None

    async def _mark_failed(run_id, reason):
        nonlocal stuck_status
        marked_failed.append((run_id, reason))
        stuck_status = PipelineRunStatus.failed

    async def _sleep(_seconds):
        nonlocal sleeps
        sleeps += 1
        if sleeps >= services.MAX_CONSECUTIVE_RESUMES + 2:
            raise KeyboardInterrupt

    monkeypatch.setattr(services, "claim_next_pending_command", AsyncMock(return_value=None))
    monkeypatch.setattr(services, "cleanup_resources", AsyncMock())
    monkeypatch.setattr(services, "mark_unresumable_run_failed", _mark_failed)
    monkeypatch.setattr(services.asyncio, "sleep", _sleep)

    with pytest.raises(KeyboardInterrupt):
        await services.run_continuous_loop(
            runner=_Runner(), interval=1, get_incomplete_run=_get_incomplete, logger=_LOG
        )

    assert len(marked_failed) == 1
    assert marked_failed[0][0] == stuck_id
    assert stuck_status == PipelineRunStatus.failed
