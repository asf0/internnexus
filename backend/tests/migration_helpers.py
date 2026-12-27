"""Shared helpers for loading and exercising Alembic migration modules."""

from __future__ import annotations

import importlib.util
from collections.abc import Iterable
from contextlib import nullcontext
from types import ModuleType, SimpleNamespace

import pytest

from tests.paths import ALEMBIC_VERSIONS


def load_migration(name: str) -> ModuleType:
    """Load an Alembic revision module by filename stem or filename."""
    stem = name.removesuffix(".py")
    path = ALEMBIC_VERSIONS / f"{stem}.py"
    spec = importlib.util.spec_from_file_location(f"migration_{stem}", path)
    assert spec is not None and spec.loader is not None, f"Could not load migration {path}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def setup_fake_index_migration(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    *,
    states: Iterable[bool | None] = (),
    failures: Iterable[Exception] = (),
    fail_prefix: str = "ALTER",
) -> tuple[ModuleType, list[str]]:
    """Patch a concurrent-index migration's `op` and `_index_state` to record DDL."""
    module = load_migration(name)
    ddl: list[str] = []
    remaining_states = list(states)
    remaining_failures = list(failures)

    def execute(statement: str) -> None:
        ddl.append(statement)
        if remaining_failures and statement.startswith(fail_prefix):
            raise remaining_failures.pop(0)

    monkeypatch.setattr(module, "_index_state", lambda _name: remaining_states.pop(0))
    monkeypatch.setattr(module.op, "execute", execute)
    monkeypatch.setattr(
        module.op, "get_context", lambda: SimpleNamespace(autocommit_block=nullcontext)
    )
    if hasattr(module, "time") and hasattr(module.time, "sleep"):
        monkeypatch.setattr(module.time, "sleep", lambda _seconds: None)
    return module, ddl
