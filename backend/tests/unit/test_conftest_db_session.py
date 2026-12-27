"""Regression tests for conftest db_session isolated schema cleanup and engine migration handling."""

from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from tests import conftest as conftest_mod


class _FakeTransaction:
    def __init__(self, events: list[str], *, fail_on_rollback: bool = False):
        self._events = events
        self._fail_on_rollback = fail_on_rollback
        self.is_active = True

    async def rollback(self):
        self._events.append("TX_ROLLBACK")
        self.is_active = False
        if self._fail_on_rollback:
            raise RuntimeError("rollback boom")


class _FakeConnection:
    def __init__(
        self,
        events: list[str],
        *,
        fail_on_run_sync: bool = False,
        fail_on_rollback: bool = False,
    ):
        self._events = events
        self._fail_on_run_sync = fail_on_run_sync
        self._fail_on_rollback = fail_on_rollback
        self._in_tx = False

    def in_transaction(self) -> bool:
        return self._in_tx

    async def execute(self, stmt):
        self._events.append(str(stmt))
        self._in_tx = True

    async def commit(self):
        self._events.append("COMMIT")
        self._in_tx = False

    async def rollback(self):
        self._events.append("CONN_ROLLBACK")
        self._in_tx = False

    async def run_sync(self, fn):
        self._events.append("RUN_SYNC_CREATE_ALL")
        self._in_tx = True
        if self._fail_on_run_sync:
            raise RuntimeError("create_all boom")

    async def begin(self):
        self._events.append("BEGIN")
        self._in_tx = True
        return _FakeTransaction(self._events, fail_on_rollback=self._fail_on_rollback)


class _FakeEngine:
    def __init__(self, conn: _FakeConnection, events: list[str]):
        self._conn = conn
        self._events = events

    @asynccontextmanager
    async def connect(self):
        try:
            yield self._conn
        finally:
            self._events.append("CONN_RETURNED_TO_POOL")


def _fake_integration_request():
    node = SimpleNamespace(
        get_closest_marker=lambda name: name == "integration",
        fspath="/repo/backend/tests/integration/test_sample.py",
    )
    return SimpleNamespace(node=node)


@pytest.mark.asyncio
async def test_db_session_resets_search_path_and_drops_schema_when_create_all_fails(
    monkeypatch: pytest.MonkeyPatch,
):
    events: list[str] = []
    conn = _FakeConnection(events, fail_on_run_sync=True)
    engine = _FakeEngine(conn, events)

    async def _not_writable(_engine):
        return False, "missing privileges"

    monkeypatch.setattr(conftest_mod, "_get_db_write_capability", _not_writable)

    gen = conftest_mod.db_session._fixture_function(engine, _fake_integration_request())
    with pytest.raises(RuntimeError, match="create_all boom"):
        await gen.__anext__()

    assert "RESET search_path" in events
    assert any(e.startswith('DROP SCHEMA IF EXISTS "test_') and e.endswith('" CASCADE') for e in events)
    assert events.index("RESET search_path") < events.index("CONN_RETURNED_TO_POOL")


@pytest.mark.asyncio
async def test_db_session_resets_search_path_and_drops_schema_when_rollback_fails(
    monkeypatch: pytest.MonkeyPatch,
):
    events: list[str] = []
    conn = _FakeConnection(events, fail_on_rollback=True)
    engine = _FakeEngine(conn, events)

    async def _not_writable(_engine):
        return False, "missing privileges"

    class _FakeSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def close(self):
            events.append("SESSION_CLOSE")

    monkeypatch.setattr(conftest_mod, "_get_db_write_capability", _not_writable)
    monkeypatch.setattr(conftest_mod, "async_sessionmaker", lambda **kwargs: _FakeSession)

    gen = conftest_mod.db_session._fixture_function(engine, _fake_integration_request())
    session = await gen.__anext__()
    assert isinstance(session, _FakeSession)
    with pytest.raises(RuntimeError, match="rollback boom"):
        await gen.__anext__()

    assert "RESET search_path" in events
    assert any(e.startswith('DROP SCHEMA IF EXISTS "test_') and e.endswith('" CASCADE') for e in events)
    assert events.index("RESET search_path") < events.index("CONN_RETURNED_TO_POOL")


@pytest.mark.asyncio
async def test_engine_fixture_fails_loudly_on_migration_syntax_error(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("SKIP_TEST_MIGRATIONS", raising=False)

    def _broken_migration(_url: str):
        raise RuntimeError("Alembic migration failed: SyntaxError in revision 0099")

    monkeypatch.setattr(conftest_mod, "run_alembic_migrations", _broken_migration)

    gen = conftest_mod.engine._fixture_function()
    with pytest.raises(RuntimeError, match="SyntaxError"):
        await gen.__anext__()


@pytest.mark.asyncio
async def test_engine_fixture_fails_loudly_in_ci_even_on_permission_error(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("CI", "true")

    def _perm_error(_url: str):
        raise RuntimeError("Alembic migration failed: permission denied for schema public")

    monkeypatch.setattr(conftest_mod, "run_alembic_migrations", _perm_error)

    gen = conftest_mod.engine._fixture_function()
    with pytest.raises(RuntimeError, match="permission denied"):
        await gen.__anext__()
