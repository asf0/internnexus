from __future__ import annotations

from types import SimpleNamespace

import pytest

from app import prune_analytics
from app.prune_analytics import prune_expired_sessions, prune_mcp_invocations


class _FakeScalars:
    def __init__(self, rows: list[int]) -> None:
        self._rows = rows

    def all(self) -> list[int]:
        return self._rows


class _FakeResult:
    def __init__(self, rowcount: int) -> None:
        self.rowcount = rowcount


class _FakeSession:
    """Minimal stand-in for a sync Session exercising the prune control flow."""

    def __init__(self, *, count: int = 0, batches: list[list[int]] | None = None) -> None:
        self._count = count
        self._batches = list(batches or [])
        self._last_rows: list[int] = []
        self.commits = 0
        self.rollbacks = 0
        self.deletes = 0
        self.selects = 0
        self.statements: list[object] = []

    def __enter__(self) -> "_FakeSession":
        return self

    def __exit__(self, *_args: object) -> bool:
        return False

    def scalar(self, stmt: object) -> int:
        self.statements.append(stmt)
        return self._count

    def rollback(self) -> None:
        self.rollbacks += 1

    def scalars(self, stmt: object) -> _FakeScalars:
        self.statements.append(stmt)
        self.selects += 1
        self._last_rows = self._batches.pop(0) if self._batches else []
        return _FakeScalars(self._last_rows)

    def execute(self, stmt: object) -> _FakeResult:
        self.statements.append(stmt)
        self.deletes += 1
        return _FakeResult(len(self._last_rows))

    def commit(self) -> None:
        self.commits += 1


def test_dry_run_counts_without_deleting() -> None:
    session = _FakeSession(count=5)
    result = prune_mcp_invocations(
        retention_days=90,
        apply=False,
        session_factory=lambda: session,
    )
    assert result == 5
    assert session.rollbacks == 1
    assert session.commits == 0
    assert session.deletes == 0


def test_apply_deletes_across_multiple_full_batches_then_empty() -> None:
    session = _FakeSession(batches=[[1, 2, 3], [4, 5, 6], []])
    result = prune_mcp_invocations(
        retention_days=30,
        apply=True,
        batch_size=3,
        session_factory=lambda: session,
    )
    assert result == 6
    assert session.deletes == 2
    assert session.commits == 2
    assert session.selects == 3


def test_apply_stops_on_partial_batch() -> None:
    session = _FakeSession(batches=[[1, 2], [99]])
    result = prune_mcp_invocations(
        retention_days=30,
        apply=True,
        batch_size=3,
        session_factory=lambda: session,
    )
    assert result == 2
    assert session.deletes == 1
    assert session.commits == 1
    assert session.selects == 1


def test_expired_sessions_dry_run_counts_without_deleting() -> None:
    session = _FakeSession(count=12)
    result = prune_expired_sessions(
        apply=False,
        session_factory=lambda: session,
    )
    assert result == 12
    assert session.rollbacks == 1
    assert session.commits == 0
    assert session.deletes == 0
    assert "sessions.expires_at" in str(session.statements[0])


def test_expired_sessions_apply_deletes_in_batches() -> None:
    session = _FakeSession(batches=[[1, 2], [3, 4], []])
    result = prune_expired_sessions(
        apply=True,
        batch_size=2,
        session_factory=lambda: session,
    )
    assert result == 4
    assert session.deletes == 2
    assert session.commits == 2
    assert session.selects == 3


def test_expired_sessions_apply_stops_on_partial_batch() -> None:
    session = _FakeSession(batches=[[1], [99]])
    result = prune_expired_sessions(
        apply=True,
        batch_size=3,
        session_factory=lambda: session,
    )
    assert result == 1
    assert session.deletes == 1
    assert session.commits == 1
    assert session.selects == 1


def test_main_prunes_both_mcp_invocations_and_expired_sessions(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[tuple[str, dict[str, object]]] = []
    monkeypatch.setattr(
        prune_analytics,
        "get_settings",
        lambda: SimpleNamespace(mcp_invocation_retention_days=90),
    )
    monkeypatch.setattr(
        prune_analytics,
        "prune_mcp_invocations",
        lambda **kwargs: calls.append(("invocations", kwargs)) or 7,
    )
    monkeypatch.setattr(
        prune_analytics,
        "prune_expired_sessions",
        lambda **kwargs: calls.append(("sessions", kwargs)) or 11,
    )
    monkeypatch.setattr("sys.argv", ["prune_analytics", "--apply", "--batch-size", "500"])

    prune_analytics.main()

    assert calls == [
        ("invocations", {"retention_days": 90, "apply": True, "batch_size": 500}),
        ("sessions", {"apply": True, "batch_size": 500}),
    ]
    out = capsys.readouterr().out
    assert "mcp_invocations prune deleted: 7 rows older than 90d" in out
    assert "sessions prune deleted: 11 expired rows" in out
