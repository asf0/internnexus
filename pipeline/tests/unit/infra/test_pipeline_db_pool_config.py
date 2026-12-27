"""Tests for pipeline Settings db_pool_size / db_max_overflow defaults and validation."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from pipeline.infra.settings import Settings

_ENV_VARS = ("DB_POOL_SIZE", "DB_MAX_OVERFLOW")


@pytest.fixture(autouse=True)
def _isolate_pool_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure DB_POOL_SIZE/DB_MAX_OVERFLOW never leak in from the shell."""
    for var in _ENV_VARS:
        monkeypatch.delenv(var, raising=False)


def test_database_pool_defaults_are_conservative(make_test_settings) -> None:
    settings = make_test_settings()

    assert settings.db_pool_size == 2
    assert settings.db_max_overflow == 2


def test_database_pool_defaults_ignore_env_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_test_settings
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("DB_POOL_SIZE=17\nDB_MAX_OVERFLOW=9\n")
    monkeypatch.setitem(Settings.model_config, "env_file", str(env_file))

    settings = make_test_settings()

    assert settings.db_pool_size == 2
    assert settings.db_max_overflow == 2


def test_database_pool_size_env_override(monkeypatch: pytest.MonkeyPatch, make_test_settings) -> None:
    monkeypatch.setenv("DB_POOL_SIZE", "10")
    monkeypatch.setenv("DB_MAX_OVERFLOW", "7")

    settings = make_test_settings()

    assert settings.db_pool_size == 10
    assert settings.db_max_overflow == 7


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("db_pool_size", 1),
        ("db_pool_size", 50),
        ("db_max_overflow", 0),
        ("db_max_overflow", 50),
    ],
)
def test_database_pool_limits_accept_boundary_values(field: str, value: int, make_test_settings) -> None:
    settings = make_test_settings(**{field: value})

    assert getattr(settings, field) == value


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("db_pool_size", 0),
        ("db_pool_size", 51),
        ("db_max_overflow", -1),
        ("db_max_overflow", 51),
    ],
)
def test_database_pool_limits_reject_unsafe_values(field: str, value: int, make_test_settings) -> None:
    with pytest.raises(ValidationError):
        make_test_settings(**{field: value})
