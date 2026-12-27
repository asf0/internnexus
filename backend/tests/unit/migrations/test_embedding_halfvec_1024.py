"""0018_embedding_halfvec_1024: session GUC reset hygiene."""

from __future__ import annotations

import importlib.util
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from tests.paths import ALEMBIC_VERSIONS

NAME = "0018_embedding_halfvec_1024"


def _load():
    spec = importlib.util.spec_from_file_location(NAME, ALEMBIC_VERSIONS / f"{NAME}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _setup_fake_op(monkeypatch: pytest.MonkeyPatch, *, fail_on_create_index: bool = False):
    module = _load()
    executed: list[str] = []

    def execute(statement: str) -> None:
        executed.append(statement)
        if fail_on_create_index and statement.startswith("CREATE INDEX"):
            raise RuntimeError("index build failed")

    fake_conn = SimpleNamespace(execute=lambda *_a, **_kw: SimpleNamespace(fetchall=lambda: []))
    monkeypatch.setattr(module.op, "execute", execute)
    monkeypatch.setattr(module.op, "get_context", lambda: SimpleNamespace(autocommit_block=nullcontext))
    monkeypatch.setattr(module.op, "get_bind", lambda: fake_conn)
    monkeypatch.setattr(module.op, "add_column", lambda *_a, **_kw: None)
    monkeypatch.setattr(module.op, "drop_column", lambda *_a, **_kw: None)
    monkeypatch.setattr(module.op, "alter_column", lambda *_a, **_kw: None)
    return module, executed


@pytest.mark.parametrize("direction", ["upgrade", "downgrade"])
def test_session_gucs_are_reset_after_index_build(monkeypatch: pytest.MonkeyPatch, direction: str) -> None:
    module, executed = _setup_fake_op(monkeypatch)
    getattr(module, direction)()

    assert "SET max_parallel_maintenance_workers = 0" in executed
    assert "SET maintenance_work_mem = '512MB'" in executed
    assert executed[-2:] == ["RESET maintenance_work_mem", "RESET max_parallel_maintenance_workers"]


@pytest.mark.parametrize("direction", ["upgrade", "downgrade"])
def test_session_gucs_are_reset_even_when_index_build_fails(
    monkeypatch: pytest.MonkeyPatch, direction: str
) -> None:
    module, executed = _setup_fake_op(monkeypatch, fail_on_create_index=True)

    with pytest.raises(RuntimeError, match="index build failed"):
        getattr(module, direction)()

    assert executed[-2:] == ["RESET maintenance_work_mem", "RESET max_parallel_maintenance_workers"]
