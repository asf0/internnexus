"""Unit tests for pipeline/runtime/sync_lock.py."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from pipeline.repositories.sync_ops import JOB_SYNC_LOCK_KEY


class _FakeConn:
    """Fake AsyncConnection tracking execute/commit/close calls."""

    def __init__(self):
        self.executed: list[tuple[str, dict]] = []
        self.commits = 0
        self.closed = False
        self.invalidated = False
        self._fail_unlock = False

    async def execute(self, sql, params=None):
        sql_text = str(sql)
        self.executed.append((sql_text, params or {}))

    async def commit(self):
        self.commits += 1

    async def invalidate(self):
        self.invalidated = True

    async def close(self):
        self.closed = True


@pytest.mark.asyncio
async def test_lock_acquires_and_releases():
    conn = _FakeConn()
    fake_engine = MagicMock()
    fake_engine.connect = AsyncMock(return_value=conn)

    with patch("pipeline.runtime.sync_lock.async_engine", fake_engine):
        from pipeline.runtime.sync_lock import job_sync_lock

        async with job_sync_lock():
            assert len(conn.executed) == 1
            assert "pg_advisory_lock" in conn.executed[0][0]
            assert conn.executed[0][1] == {"key": JOB_SYNC_LOCK_KEY}
            assert conn.commits == 1
            assert not conn.closed

        assert len(conn.executed) == 2
        assert "pg_advisory_unlock" in conn.executed[1][0]
        assert conn.commits == 2
        assert conn.closed


@pytest.mark.asyncio
async def test_lock_releases_on_exception():
    conn = _FakeConn()
    fake_engine = MagicMock()
    fake_engine.connect = AsyncMock(return_value=conn)

    with patch("pipeline.runtime.sync_lock.async_engine", fake_engine):
        from pipeline.runtime.sync_lock import job_sync_lock

        with pytest.raises(ValueError, match="boom"):
            async with job_sync_lock():
                raise ValueError("boom")

        assert "pg_advisory_unlock" in conn.executed[-1][0]
        assert conn.closed


@pytest.mark.asyncio
async def test_lock_releases_on_early_return():
    conn = _FakeConn()
    fake_engine = MagicMock()
    fake_engine.connect = AsyncMock(return_value=conn)

    with patch("pipeline.runtime.sync_lock.async_engine", fake_engine):
        from pipeline.runtime.sync_lock import job_sync_lock

        async def _early_return():
            async with job_sync_lock():
                return "result"

        result = await _early_return()
        assert result == "result"
        assert "pg_advisory_unlock" in conn.executed[-1][0]
        assert conn.closed


@pytest.mark.asyncio
async def test_unlock_error_does_not_mask_original_exception():
    conn = _FakeConn()

    original_exc = ValueError("original error")

    async def fail_unlock(sql, params=None):
        if "pg_advisory_unlock" in str(sql):
            raise RuntimeError("unlock failed")

    conn.execute = fail_unlock
    fake_engine = MagicMock()
    fake_engine.connect = AsyncMock(return_value=conn)

    with patch("pipeline.runtime.sync_lock.async_engine", fake_engine):
        from pipeline.runtime.sync_lock import job_sync_lock

        with pytest.raises(ValueError, match="original error"):
            async with job_sync_lock():
                raise original_exc

        assert conn.invalidated
        assert conn.closed


@pytest.mark.asyncio
async def test_lock_acquire_failure_closes_connection():
    conn = _FakeConn()

    async def fail_lock(sql, params=None):
        raise RuntimeError("connection refused")

    conn.execute = fail_lock
    fake_engine = MagicMock()
    fake_engine.connect = AsyncMock(return_value=conn)

    with patch("pipeline.runtime.sync_lock.async_engine", fake_engine):
        from pipeline.runtime.sync_lock import job_sync_lock

        with pytest.raises(RuntimeError, match="connection refused"):
            async with job_sync_lock():
                pass

        assert conn.closed


@pytest.mark.asyncio
async def test_lock_uses_dedicated_connection_not_session():
    """Verify the lock uses async_engine.connect(), not AsyncSessionLocal()."""
    conn = _FakeConn()
    fake_engine = MagicMock()
    fake_engine.connect = AsyncMock(return_value=conn)

    session_local_calls = []

    class _FakeSessionLocal:
        def __call__(self):
            session_local_calls.append(1)
            raise AssertionError("Should not use AsyncSessionLocal for advisory lock")

    with patch("pipeline.runtime.sync_lock.async_engine", fake_engine):
        from pipeline.runtime.sync_lock import job_sync_lock

        async with job_sync_lock():
            pass

    assert len(session_local_calls) == 0
    assert len(conn.executed) == 2


# -- pipeline_run_lock: non-blocking "a run is active" lock --


class _TryLockConn(_FakeConn):
    def __init__(self, acquired: bool):
        super().__init__()
        self.acquired = acquired

    async def execute(self, sql, params=None):
        await super().execute(sql, params)
        result = MagicMock()
        result.scalar.return_value = self.acquired
        return result


def _engine_returning(*conns):
    engine = MagicMock()
    engine.connect = AsyncMock(side_effect=list(conns))
    return engine


@pytest.mark.asyncio
async def test_run_lock_is_non_blocking_session_lock_with_its_own_key():
    from internnexus_core.locks import PIPELINE_RUN_LOCK_KEY
    from pipeline.runtime.sync_lock import pipeline_run_lock

    conn = _TryLockConn(acquired=True)
    with patch("pipeline.runtime.sync_lock.async_engine", _engine_returning(conn)):
        async with pipeline_run_lock() as held:
            assert held is True
            assert "pg_try_advisory_lock" in conn.executed[0][0]
            assert "pg_advisory_lock(" not in conn.executed[0][0]
            assert conn.executed[0][1] == {"key": PIPELINE_RUN_LOCK_KEY}
            assert not conn.closed
        assert "pg_advisory_unlock" in conn.executed[-1][0]
        assert conn.closed
    assert PIPELINE_RUN_LOCK_KEY != JOB_SYNC_LOCK_KEY


@pytest.mark.asyncio
async def test_run_lock_busy_yields_false_and_releases_the_connection():
    from pipeline.runtime.sync_lock import pipeline_run_lock

    conn = _TryLockConn(acquired=False)
    with patch("pipeline.runtime.sync_lock.async_engine", _engine_returning(conn)):
        async with pipeline_run_lock() as held:
            assert held is False
        assert conn.closed
        assert not any("pg_advisory_unlock" in sql for sql, _ in conn.executed)


@pytest.mark.asyncio
async def test_run_lock_is_reentrant_within_one_task_and_released_after():
    from pipeline.runtime.sync_lock import pipeline_run_lock

    first, second = _TryLockConn(True), _TryLockConn(True)
    engine = _engine_returning(first, second)
    with patch("pipeline.runtime.sync_lock.async_engine", engine):
        async with pipeline_run_lock() as outer:
            async with pipeline_run_lock() as inner:
                assert (outer, inner) == (True, True)
            assert engine.connect.await_count == 1
        async with pipeline_run_lock() as again:
            assert again is True
        assert engine.connect.await_count == 2


@pytest.mark.asyncio
async def test_run_lock_releases_on_exception():
    from pipeline.runtime.sync_lock import pipeline_run_lock

    conn = _TryLockConn(True)
    with patch("pipeline.runtime.sync_lock.async_engine", _engine_returning(conn)):
        with pytest.raises(ValueError, match="boom"):
            async with pipeline_run_lock():
                raise ValueError("boom")
        assert "pg_advisory_unlock" in conn.executed[-1][0]
        assert conn.closed


@pytest.mark.asyncio
async def test_run_lock_connection_is_invalidated_when_unlock_fails():
    from pipeline.runtime.sync_lock import pipeline_run_lock

    class _Conn(_TryLockConn):
        invalidated = False

        async def execute(self, sql, params=None):
            if "pg_advisory_unlock" in str(sql):
                raise RuntimeError("connection lost")
            return await super().execute(sql, params)

        async def invalidate(self):
            self.invalidated = True

    conn = _Conn(True)
    with patch("pipeline.runtime.sync_lock.async_engine", _engine_returning(conn)):
        async with pipeline_run_lock():
            pass
    assert conn.invalidated and conn.closed


@pytest.mark.asyncio
async def test_job_sync_lock_invalidates_and_closes_on_cancelled_acquire_and_unlock():
    import asyncio
    from pipeline.runtime.sync_lock import job_sync_lock

    conn_acq = _FakeConn()

    async def cancel_on_lock(_sql, _params=None):
        raise asyncio.CancelledError()

    conn_acq.execute = cancel_on_lock
    with patch("pipeline.runtime.sync_lock.async_engine", _engine_returning(conn_acq)):
        with pytest.raises(asyncio.CancelledError):
            async with job_sync_lock():
                pass
    assert conn_acq.invalidated and conn_acq.closed

    conn_unlock = _FakeConn()

    async def cancel_on_unlock(sql, _params=None):
        if "pg_advisory_unlock" in str(sql):
            raise asyncio.CancelledError()

    conn_unlock.execute = cancel_on_unlock
    with patch("pipeline.runtime.sync_lock.async_engine", _engine_returning(conn_unlock)):
        with pytest.raises(asyncio.CancelledError):
            async with job_sync_lock():
                pass
    assert conn_unlock.invalidated and conn_unlock.closed


@pytest.mark.asyncio
async def test_run_lock_invalidates_and_closes_on_cancelled_acquire_and_unlock():
    import asyncio
    from pipeline.runtime.sync_lock import pipeline_run_lock

    conn_acq = _TryLockConn(True)

    async def cancel_on_lock(_sql, _params=None):
        raise asyncio.CancelledError()

    conn_acq.execute = cancel_on_lock
    with patch("pipeline.runtime.sync_lock.async_engine", _engine_returning(conn_acq)):
        with pytest.raises(asyncio.CancelledError):
            async with pipeline_run_lock():
                pass
    assert conn_acq.invalidated and conn_acq.closed

    conn_unlock = _TryLockConn(True)

    async def cancel_on_unlock(sql, params=None):
        if "pg_advisory_unlock" in str(sql):
            raise asyncio.CancelledError()
        return await _TryLockConn.execute(conn_unlock, sql, params)

    conn_unlock.execute = cancel_on_unlock
    with patch("pipeline.runtime.sync_lock.async_engine", _engine_returning(conn_unlock)):
        with pytest.raises(asyncio.CancelledError):
            async with pipeline_run_lock():
                pass
    assert conn_unlock.invalidated and conn_unlock.closed
