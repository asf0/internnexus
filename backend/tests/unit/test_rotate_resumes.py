from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet

from app import rotate_resumes as module
from app.services.users import resume as resume_service


class _Result:
    def __init__(self, value: object) -> None:
        self._value = value

    def all(self) -> object:
        return self._value

    def one_or_none(self) -> object:
        return self._value


class _FakeSession:
    """Serves ids for the first query, then one row per id; records locking and commits."""

    def __init__(self, rows: list[SimpleNamespace]) -> None:
        self.rows = {row.id: row for row in rows}
        self._pending = [row.id for row in rows]
        self._listed = False
        self.commits = 0
        self.rollbacks = 0
        self.locked_selects = 0

    def __enter__(self) -> "_FakeSession":
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def scalars(self, stmt) -> _Result:  # noqa: ANN001
        if not self._listed:
            self._listed = True
            return _Result(list(self._pending))
        if getattr(stmt, "_for_update_arg", None) is not None:
            self.locked_selects += 1
        return _Result(self.rows[self._pending.pop(0)])

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1


@pytest.fixture
def keys(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    settings = SimpleNamespace(
        resume_encryption_key=Fernet.generate_key().decode(),
        auth_secret="legacy-secret-legacy-secret-legacy",
        previous_resume_encryption_keys=[],
    )
    monkeypatch.setattr(resume_service, "get_settings", lambda: settings)
    monkeypatch.setattr(module, "get_sync_engine", lambda: object())
    return settings


def _use_session(monkeypatch: pytest.MonkeyPatch, session: _FakeSession) -> None:
    monkeypatch.setattr(module, "Session", lambda _engine: session)


def test_rotation_reencrypts_rows_written_under_a_previous_key(monkeypatch, keys) -> None:
    old_key = keys.resume_encryption_key
    row = SimpleNamespace(id=uuid4(), encrypted_resume_text=resume_service.encrypt_resume_text("my resume"))
    keys.resume_encryption_key = Fernet.generate_key().decode()
    keys.previous_resume_encryption_keys = [old_key]
    session = _FakeSession([row])
    _use_session(monkeypatch, session)

    scanned, rotated, failed = module.rotate_resumes(apply=True)

    assert (scanned, rotated, failed) == (1, 1, [])
    assert resume_service.decrypt_resume_text_dedicated(row.encrypted_resume_text) == "my resume"
    assert session.locked_selects == 1  # the row is locked while it is rewritten
    assert session.commits >= 1


def test_rotation_reports_undecryptable_rows_and_keeps_going(monkeypatch, keys) -> None:
    lost = SimpleNamespace(id=uuid4(), encrypted_resume_text=Fernet(Fernet.generate_key()).encrypt(b"x").decode())
    fine = SimpleNamespace(id=uuid4(), encrypted_resume_text=resume_service.encrypt_resume_text("kept"))
    original_lost = lost.encrypted_resume_text
    session = _FakeSession([lost, fine])
    _use_session(monkeypatch, session)

    scanned, rotated, failed = module.rotate_resumes(apply=True)

    assert (scanned, rotated) == (2, 1)
    assert failed == [lost.id]
    assert lost.encrypted_resume_text == original_lost  # never overwritten
    assert resume_service.decrypt_resume_text_dedicated(fine.encrypted_resume_text) == "kept"


def test_dry_run_changes_nothing_and_takes_no_locks(monkeypatch, keys) -> None:
    row = SimpleNamespace(id=uuid4(), encrypted_resume_text=resume_service.encrypt_resume_text("my resume"))
    before = row.encrypted_resume_text
    session = _FakeSession([row])
    _use_session(monkeypatch, session)

    assert module.rotate_resumes(apply=False) == (1, 1, [])
    assert row.encrypted_resume_text == before
    assert session.commits == 0
    assert session.locked_selects == 0


def test_cli_exits_non_zero_when_rows_cannot_be_decrypted(monkeypatch, keys, capsys) -> None:
    lost_id = uuid4()
    monkeypatch.setattr(module, "rotate_resumes", lambda **_kwargs: (3, 2, [lost_id]))
    monkeypatch.setattr("sys.argv", ["rotate_resumes"])

    with pytest.raises(SystemExit) as exc_info:
        module.main()

    assert exc_info.value.code == 1
    assert str(lost_id) in capsys.readouterr().out
