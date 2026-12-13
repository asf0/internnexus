"""Command lease heartbeat and claim-guarded finish."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from pipeline.infra.models import PipelineCommandStatus
from pipeline.runtime import commands, services


class _Session:
    def __init__(self, log, rowcount=1):
        self._log = log
        self._rowcount = rowcount

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def execute(self, stmt):
        self._log.append(stmt)
        return SimpleNamespace(rowcount=self._rowcount)

    async def commit(self):
        pass


@pytest.mark.asyncio
async def test_finish_is_guarded_by_running_status_and_claim(monkeypatch):
    log = []
    monkeypatch.setattr(commands, "AsyncSessionLocal", lambda: _Session(log))
    claimed_at = datetime(2026, 1, 1, tzinfo=timezone.utc)

    await commands.mark_command_completed(uuid4(), {"ok": 1}, claimed_at=claimed_at)

    compiled = log[0].compile(dialect=postgresql.dialect())
    sql = str(compiled)
    assert "pipeline_commands.status =" in sql
    assert "pipeline_commands.started_at =" in sql
    assert PipelineCommandStatus.running in compiled.params.values()
    assert claimed_at in compiled.params.values()


@pytest.mark.asyncio
async def test_stale_worker_finish_is_discarded_without_error(monkeypatch, caplog):
    monkeypatch.setattr(commands, "AsyncSessionLocal", lambda: _Session([], rowcount=0))
    with caplog.at_level("WARNING"):
        await commands.mark_command_failed(uuid4(), RuntimeError("x"), claimed_at=datetime.now(timezone.utc))
    assert "outcome discarded" in caplog.text


@pytest.mark.asyncio
async def test_heartbeat_refreshes_started_at_and_tracks_new_identity(monkeypatch):
    log = []
    monkeypatch.setattr(commands, "AsyncSessionLocal", lambda: _Session(log))
    original = datetime(2026, 1, 1, tzinfo=timezone.utc)
    lease = commands.CommandLease(uuid4(), original, interval_seconds=0.01)

    async with lease:
        await asyncio.sleep(0.08)

    assert log, "heartbeat never fired"
    assert lease.started_at > original
    assert "started_at" in log[0].compile(dialect=postgresql.dialect()).params


@pytest.mark.asyncio
async def test_heartbeat_stops_when_claim_lost(monkeypatch):
    log = []
    monkeypatch.setattr(commands, "AsyncSessionLocal", lambda: _Session(log, rowcount=0))
    lease = commands.CommandLease(uuid4(), datetime.now(timezone.utc), interval_seconds=0.01)

    async with lease:
        await asyncio.sleep(0.08)

    assert lease.lost is True
    assert len(log) == 1


@pytest.mark.asyncio
async def test_run_pipeline_command_finishes_with_lease_identity(monkeypatch):
    started = datetime(2026, 1, 1, tzinfo=timezone.utc)
    seen = {}

    async def _completed(command_id, result, run_id=None, claimed_at=None):
        seen["claimed_at"] = claimed_at

    async def _run():
        return {"ok": True}

    monkeypatch.setattr(services, "mark_command_completed", _completed)
    runner = SimpleNamespace(run=_run, resume_run_id=None)
    command = SimpleNamespace(
        id=uuid4(), step=None, dry_run=False, process_all=False, test_mode=False, limit=None, started_at=started
    )
    # Long interval: heartbeat must not fire during this short run.
    monkeypatch.setattr(commands, "get_config", lambda: SimpleNamespace(pipeline=SimpleNamespace(command_lease_seconds=3000)))

    await services.run_pipeline_command(runner, command, SimpleNamespace(info=lambda *a, **k: None))

    assert seen["claimed_at"] == started


@pytest.mark.asyncio
async def test_skipped_ai_step_command_is_marked_failed_without_raising(monkeypatch):
    """A skipped AI step is recorded as failed but must not trip the continuous loop's error backoff."""
    failed = {}

    async def _failed(command_id, exc, run_id=None, claimed_at=None):
        failed["exc"] = exc

    async def _completed(*_a, **_k):
        raise AssertionError("a skipped step must not be marked completed")

    async def _run_selected_step(_runner, _args):
        raise services.AIStepSkippedError("step 'classify' skipped: AI endpoint unreachable")

    monkeypatch.setattr(services, "mark_command_failed", _failed)
    monkeypatch.setattr(services, "mark_command_completed", _completed)
    monkeypatch.setattr(services, "run_selected_step", _run_selected_step)
    monkeypatch.setattr(commands, "get_config", lambda: SimpleNamespace(pipeline=SimpleNamespace(command_lease_seconds=3000)))
    command = SimpleNamespace(
        id=uuid4(), step="classify", dry_run=False, process_all=False, test_mode=False, limit=None, started_at=None
    )

    await services.run_pipeline_command(SimpleNamespace(resume_run_id=None), command, SimpleNamespace(info=lambda *a, **k: None))

    assert isinstance(failed["exc"], services.AIStepSkippedError)
