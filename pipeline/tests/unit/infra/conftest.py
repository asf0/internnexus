"""Shared Settings factory for pipeline infra unit tests."""

from __future__ import annotations

import pytest

from pipeline.infra.settings import Settings

_REQUIRED_SETTINGS: dict[str, object] = {
    "postgres_db": "test_db",
    "postgres_user": "test",
    "postgres_password": "test",
    "postgres_host": "localhost",
    "postgres_port": 5432,
    "embedding_model": "qwen3-embedding-4b",
    "openai_base_url": "http://localhost:8080/v1",
}


@pytest.fixture
def make_test_settings():
    """Construct Settings with required fields only and _env_file=None to block repo .env leakage."""

    def _build(**overrides: object) -> Settings:
        return Settings(_env_file=None, **{**_REQUIRED_SETTINGS, **overrides})  # type: ignore[arg-type, call-arg]

    return _build
