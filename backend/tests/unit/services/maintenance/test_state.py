from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from app.services.maintenance import state


@pytest.fixture(autouse=True)
def _reset_cache():
    state.invalidate_cache()
    yield
    state.invalidate_cache()


class _FakeSession:
    def __init__(self, row):
        self.row = row
        self.gets = 0

    async def get(self, _model, _id, **_kwargs):
        self.gets += 1
        return self.row


def _install_session(monkeypatch, session) -> None:
    @asynccontextmanager
    async def factory():
        yield session

    monkeypatch.setattr(state.db_runtime, "AsyncSessionLocal", factory, raising=False)


@pytest.mark.asyncio
async def test_missing_row_reads_as_disabled(monkeypatch) -> None:
    _install_session(monkeypatch, _FakeSession(None))
    assert (await state.get_cached_status()).enabled is False


@pytest.mark.asyncio
async def test_status_is_cached_within_ttl_and_invalidate_forces_reread(monkeypatch) -> None:
    session = _FakeSession(SimpleNamespace(enabled=True, message="m", updated_at=None))
    _install_session(monkeypatch, session)

    first = await state.get_cached_status()
    second = await state.get_cached_status()
    assert first.enabled and second.enabled
    assert session.gets == 1

    state.invalidate_cache()
    await state.get_cached_status()
    assert session.gets == 2


@pytest.mark.asyncio
async def test_cache_expires_after_ttl(monkeypatch) -> None:
    session = _FakeSession(SimpleNamespace(enabled=False, message=None, updated_at=None))
    _install_session(monkeypatch, session)
    now = [100.0]
    monkeypatch.setattr(state, "monotonic", lambda: now[0])

    await state.get_cached_status()
    await state.get_cached_status()
    assert session.gets == 1
    now[0] += state.CACHE_TTL_SECONDS + 0.1
    await state.get_cached_status()
    assert session.gets == 2


@pytest.mark.asyncio
async def test_concurrent_misses_share_one_read(monkeypatch) -> None:
    release = asyncio.Event()

    class _SlowSession(_FakeSession):
        async def get(self, *args, **kwargs):
            await release.wait()
            return await super().get(*args, **kwargs)

    session = _SlowSession(SimpleNamespace(enabled=True, message=None, updated_at=None))
    _install_session(monkeypatch, session)

    waiters = [asyncio.ensure_future(state.get_cached_status()) for _ in range(10)]
    await asyncio.sleep(0)
    release.set()
    results = await asyncio.gather(*waiters)
    assert all(r.enabled for r in results)
    assert session.gets == 1


@pytest.mark.asyncio
async def test_slow_read_times_out_and_fails_open(monkeypatch) -> None:
    class _HangingSession(_FakeSession):
        async def get(self, *args, **kwargs):
            await asyncio.sleep(10)

    _install_session(monkeypatch, _HangingSession(None))
    monkeypatch.setattr(state, "READ_TIMEOUT_SECONDS", 0.01)
    assert (await state.get_cached_status()).enabled is False


@pytest.mark.asyncio
async def test_read_started_before_invalidate_does_not_repopulate_cache(monkeypatch) -> None:
    release = asyncio.Event()

    class _SlowSession(_FakeSession):
        async def get(self, *args, **kwargs):
            await release.wait()
            return await super().get(*args, **kwargs)

    session = _SlowSession(SimpleNamespace(enabled=True, message=None, updated_at=None))
    _install_session(monkeypatch, session)

    stale = asyncio.ensure_future(state.get_cached_status())
    await asyncio.sleep(0)
    state.invalidate_cache()
    release.set()
    await stale
    assert state._cache is None


@pytest.mark.asyncio
async def test_read_failure_fails_open(monkeypatch) -> None:
    @asynccontextmanager
    async def broken():
        raise ConnectionRefusedError("db down")
        yield  # pragma: no cover

    monkeypatch.setattr(state.db_runtime, "AsyncSessionLocal", broken, raising=False)
    status = await state.get_cached_status()
    assert status.enabled is False


def test_build_upsert_targets_singleton_row() -> None:
    actor = uuid4()
    sql = str(
        state.build_upsert(enabled=True, message="hi", actor_user_id=actor).compile(
            dialect=postgresql.dialect()
        )
    )
    assert "INSERT INTO maintenance_state" in sql
    assert "ON CONFLICT (id) DO UPDATE" in sql


@pytest.mark.asyncio
async def test_set_maintenance_executes_upsert_without_committing() -> None:
    executed = []

    class _Db:
        async def execute(self, stmt):
            executed.append(stmt)

        async def commit(self):  # pragma: no cover - must not be called
            raise AssertionError("set_maintenance must not commit")

    await state.set_maintenance(_Db(), enabled=True, message=None, actor_user_id=None)
    assert len(executed) == 1
