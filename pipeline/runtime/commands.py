from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select, update

from pipeline.infra.db import AsyncSessionLocal
from pipeline.infra.models import PipelineCommand, PipelineCommandStatus
from pipeline.infra.pipeline_config import get_config

logger = logging.getLogger(__name__)


async def claim_next_pending_command() -> PipelineCommand | None:
    async with AsyncSessionLocal() as session:
        now = datetime.now(timezone.utc)
        stale_before = now - timedelta(seconds=get_config().pipeline.command_lease_seconds)
        await session.execute(
            update(PipelineCommand)
            .where(
                PipelineCommand.status == PipelineCommandStatus.running,
                PipelineCommand.started_at < stale_before,
            )
            .values(
                status=PipelineCommandStatus.pending,
                started_at=None,
                error_message="Recovered after command lease expired",
            )
        )
        result = await session.execute(
            select(PipelineCommand)
            .where(PipelineCommand.status == PipelineCommandStatus.pending)
            .order_by(PipelineCommand.created_at.asc())
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        command = result.scalar_one_or_none()
        if command is None:
            await session.rollback()
            return None

        command.status = PipelineCommandStatus.running
        command.started_at = now
        command.error_message = None
        await session.commit()
        await session.refresh(command)
        session.expunge(command)
        return command


class CommandLease:
    """Heartbeat that keeps a running command's lease fresh.

    ``claim_next_pending_command`` re-queues running commands whose
    ``started_at`` is older than ``command_lease_seconds``. While a command
    runs, this refreshes ``started_at`` periodically so a long run is not
    mistaken for a dead worker. Each refresh only applies to the row's current
    claim (status running and the last ``started_at`` we wrote); if it no
    longer matches, the claim was lost and the heartbeat stops.

    ``started_at`` is the current claim identity and must be passed to
    ``mark_command_*`` so a stale worker cannot overwrite a re-claimed command.
    Leave the context before marking so no refresh races the finish.
    """

    def __init__(self, command_id, started_at: datetime | None, interval_seconds: float | None = None) -> None:
        self.command_id = command_id
        self.started_at = started_at
        self.lost = False
        if interval_seconds is None:
            interval_seconds = max(1.0, get_config().pipeline.command_lease_seconds / 3)
        self._interval = interval_seconds
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()

    async def beat(self) -> bool:
        """Refresh started_at once; return False if the claim is no longer ours."""
        new_started_at = datetime.now(timezone.utc)
        async with AsyncSessionLocal() as session:
            result = await session.execute(
                update(PipelineCommand)
                .where(
                    PipelineCommand.id == self.command_id,
                    PipelineCommand.status == PipelineCommandStatus.running,
                    PipelineCommand.started_at == self.started_at,
                )
                .values(started_at=new_started_at)
            )
            await session.commit()
        if not getattr(result, "rowcount", 0):
            return False
        self.started_at = new_started_at
        return True

    async def _run(self) -> None:
        while True:
            try:
                await asyncio.wait_for(self._stop.wait(), self._interval)
                return  # asked to stop between beats, never mid-write
            except asyncio.TimeoutError:
                pass
            try:
                if not await self.beat():
                    self.lost = True
                    logger.warning("Pipeline command %s lost its claim; stopping heartbeat", self.command_id)
                    return
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001  # a missed beat must not kill the running command
                logger.warning("Pipeline command %s heartbeat failed: %s", self.command_id, exc)

    async def __aenter__(self) -> CommandLease:
        self._task = asyncio.create_task(self._run())
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._task is not None:
            # Let an in-flight beat finish so started_at stays in step with the DB.
            self._stop.set()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        if self.lost:
            logger.warning("Pipeline command %s lost its claim while running", self.command_id)


async def _finish_command(
    command_id,
    *,
    status: PipelineCommandStatus,
    run_id,
    claimed_at: datetime | None = None,
    **values: Any,
) -> None:
    """Record the outcome only if the command is still running under our claim."""
    conditions = [
        PipelineCommand.id == command_id,
        PipelineCommand.status == PipelineCommandStatus.running,
    ]
    if claimed_at is not None:
        conditions.append(PipelineCommand.started_at == claimed_at)
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            update(PipelineCommand)
            .where(*conditions)
            .values(
                status=status,
                completed_at=datetime.now(timezone.utc),
                run_id=run_id,
                **values,
            )
        )
        await session.commit()
    if getattr(result, "rowcount", 1) == 0:
        logger.warning("Pipeline command %s was no longer running under this claim; outcome discarded", command_id)


async def mark_command_completed(
    command_id, result: dict[str, Any] | None = None, run_id=None, claimed_at: datetime | None = None
) -> None:
    await _finish_command(
        command_id, status=PipelineCommandStatus.completed, run_id=run_id, claimed_at=claimed_at, result=result
    )


async def mark_command_failed(
    command_id, error: BaseException, run_id=None, claimed_at: datetime | None = None
) -> None:
    await _finish_command(
        command_id, status=PipelineCommandStatus.failed, run_id=run_id, claimed_at=claimed_at, error_message=str(error)
    )


async def release_command(command_id, claimed_at: datetime | None = None) -> None:
    """Put a claimed-but-unrun command back to pending (only under our claim)."""
    conditions = [
        PipelineCommand.id == command_id,
        PipelineCommand.status == PipelineCommandStatus.running,
    ]
    if claimed_at is not None:
        conditions.append(PipelineCommand.started_at == claimed_at)
    async with AsyncSessionLocal() as session:
        await session.execute(
            update(PipelineCommand)
            .where(*conditions)
            .values(status=PipelineCommandStatus.pending, started_at=None, error_message=None)
        )
        await session.commit()
