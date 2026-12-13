from __future__ import annotations

import pytest

from app import maintenance as cli


def test_on_with_message_persists(monkeypatch, capsys) -> None:
    calls = []
    monkeypatch.setattr(cli, "set_maintenance_sync", lambda **kw: calls.append(kw))
    cli.main(["on", "--message", "  Back soon  "])
    assert calls == [{"enabled": True, "message": "Back soon"}]
    assert "enabled" in capsys.readouterr().out


def test_off_clears_message(monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(cli, "set_maintenance_sync", lambda **kw: calls.append(kw))
    cli.main(["off"])
    assert calls == [{"enabled": False, "message": None}]


def test_status_prints_state(monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli, "read_maintenance_sync", lambda: (True, "Migrating"))
    cli.main(["status"])
    assert "ON (Migrating)" in capsys.readouterr().out


def test_overlong_message_is_rejected(monkeypatch) -> None:
    monkeypatch.setattr(cli, "set_maintenance_sync", lambda **kw: pytest.fail("must not persist"))
    with pytest.raises(SystemExit):
        cli.main(["on", "--message", "x" * 501])


def test_set_maintenance_sync_upserts_and_audits() -> None:
    class _Session:
        def __init__(self):
            self.executed, self.added, self.committed = [], [], False

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, stmt):
            self.executed.append(stmt)

        def add(self, obj):
            self.added.append(obj)

        def commit(self):
            self.committed = True

    session = _Session()
    cli.set_maintenance_sync(enabled=True, message="m", session_factory=lambda: session)
    assert len(session.executed) == 1
    assert session.committed
    (audit,) = session.added
    assert audit.action == "maintenance.enable"
    assert audit.actor_email == "cli"
