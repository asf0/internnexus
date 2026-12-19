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
async def test_later_full_runs_merge_into_an_earlier_full_run(monkeypatch) -> None:
    queue = [
        _command(step="embed"),
        _command(step=None, test_mode=True),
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
        if command.step is None and command.test_mode:
            raise RuntimeError("boom")  # a failed ingest still counts as the ingest

    async def _completed(command_id, outcome, run_id, claimed_at=None):
        merged.append((outcome["merged"], run_id))

    monkeypatch.setattr(services, "claim_next_pending_command", _claim)
    monkeypatch.setattr(services, "run_pipeline_command", _run)
    monkeypatch.setattr(services, "mark_command_completed", _completed)

    result = await services.run_pending_commands(SimpleNamespace(), _LOG)

    assert result == (5, True, 1)
    assert ran == [("embed", False), (None, False), ("classify", False), (None, True)]
    assert merged == [(True, "run-1")]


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
