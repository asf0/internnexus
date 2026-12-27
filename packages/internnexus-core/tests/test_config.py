from __future__ import annotations

import pytest
from pydantic import ValidationError
from sqlalchemy import make_url

from internnexus_core.config import (
    DatabasePoolSettingsMixin,
    EmbeddingSettingsMixin,
    PostgresSettingsMixin,
)


def _settings(**overrides: object) -> PostgresSettingsMixin:
    values: dict[str, object] = dict(
        postgres_db="internnexus",
        postgres_user="app",
        postgres_password="plain",
        postgres_host="db",
        postgres_port=5432,
    )
    values.update(overrides)
    return PostgresSettingsMixin(**values)


def test_plain_credentials_render_the_same_url_as_before() -> None:
    assert _settings().resolved_database_url == "postgresql+asyncpg://app:plain@db:5432/internnexus"


@pytest.mark.parametrize("password", ["p@ss", "a:b", "x/y", "50%off", "q#frag", "sp ace", "evil@other-host:1/db?x=1"])
def test_special_characters_in_the_password_do_not_change_the_target(password: str) -> None:
    url = make_url(_settings(postgres_password=password).resolved_database_url)

    assert url.password == password
    assert (url.username, url.host, url.port, url.database) == ("app", "db", 5432, "internnexus")
    assert url.drivername == "postgresql+asyncpg"


class TestDatabasePoolSettingsMixin:
    def test_defaults_and_subclass_override(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("DB_POOL_SIZE", raising=False)
        monkeypatch.delenv("DB_MAX_OVERFLOW", raising=False)

        base = DatabasePoolSettingsMixin()
        assert base.db_pool_size == 5
        assert base.db_max_overflow == 5

        class _SmallPoolSettings(DatabasePoolSettingsMixin):
            db_pool_size: int = 2
            db_max_overflow: int = 2

        small = _SmallPoolSettings()
        assert small.db_pool_size == 2
        assert small.db_max_overflow == 2

        with pytest.raises(ValidationError, match="db_pool_size must be between 1 and 50"):
            _SmallPoolSettings(db_pool_size=0)
        with pytest.raises(ValidationError, match="db_max_overflow must be between 0 and 50"):
            _SmallPoolSettings(db_max_overflow=51)

    @pytest.mark.parametrize(
        ("field", "value"),
        [("db_pool_size", 1), ("db_pool_size", 50), ("db_max_overflow", 0), ("db_max_overflow", 50)],
    )
    def test_boundary_values_accepted(self, field: str, value: int) -> None:
        settings = DatabasePoolSettingsMixin(**{field: value})
        assert getattr(settings, field) == value

    @pytest.mark.parametrize(
        ("field", "value"),
        [("db_pool_size", 0), ("db_pool_size", 51), ("db_max_overflow", -1), ("db_max_overflow", 51)],
    )
    def test_out_of_range_values_rejected(self, field: str, value: int) -> None:
        with pytest.raises(ValidationError):
            DatabasePoolSettingsMixin(**{field: value})


class TestEmbeddingSettingsMixin:
    def test_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for var in (
            "EMBEDDING_DIMENSIONS",
            "EMBEDDING_TIMEOUT_SECONDS",
            "EMBEDDING_API_KEY",
        ):
            monkeypatch.delenv(var, raising=False)

        settings = EmbeddingSettingsMixin(
            embedding_model="qwen3-embedding-4b",
            openai_base_url="http://localhost:8080/v1",
        )
        assert settings.embedding_model == "qwen3-embedding-4b"
        assert settings.embedding_dimensions == 1024
        assert settings.openai_base_url == "http://localhost:8080/v1"
        assert settings.embedding_timeout_seconds == 180.0
        assert settings.embedding_api_key is None

    @pytest.mark.parametrize("dimensions", [0, 512, 768, 1536])
    def test_rejects_non_1024_dimensions(self, dimensions: int) -> None:
        with pytest.raises(ValidationError, match="EMBEDDING_DIMENSIONS must equal 1024"):
            EmbeddingSettingsMixin(
                embedding_model="qwen3-embedding-4b",
                openai_base_url="http://localhost:8080/v1",
                embedding_dimensions=dimensions,
            )
