"""Shared pydantic-settings building blocks for backend and pipeline configs."""

from __future__ import annotations

from functools import lru_cache
from typing import Callable, Protocol, cast

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings
from sqlalchemy import URL


class PostgresSettingsMixin(BaseSettings):
    """Postgres connection fields shared by every service Settings class."""

    postgres_db: str
    postgres_user: str
    postgres_password: str
    postgres_host: str
    postgres_port: int

    @property
    def resolved_database_url(self) -> str:
        # URL.create escapes each part. Formatting the string by hand broke on
        # a password (or user) containing "@", ":", "/", "#" or "%": the
        # service then connected to the wrong host or failed to start.
        return URL.create(
            "postgresql+asyncpg",
            username=self.postgres_user,
            password=self.postgres_password,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        ).render_as_string(hide_password=False)


class DatabasePoolSettingsMixin(BaseSettings):
    """Database connection pool fields and bounds shared across services.

    Subclasses may override ``db_pool_size`` and ``db_max_overflow`` defaults
    (for example 5/5 for the API server and 2/2 for the job worker) while
    inheriting the range validators.
    """

    db_pool_size: int = 5
    db_max_overflow: int = 5

    @field_validator("db_pool_size")
    @classmethod
    def validate_pool_size(cls, value: int) -> int:
        if not 1 <= value <= 50:
            raise ValueError("db_pool_size must be between 1 and 50")
        return value

    @field_validator("db_max_overflow")
    @classmethod
    def validate_pool_overflow(cls, value: int) -> int:
        if not 0 <= value <= 50:
            raise ValueError("db_max_overflow must be between 0 and 50")
        return value


class EmbeddingSettingsMixin(BaseSettings):
    """Embedding provider fields and vector-dimension guard shared across services."""

    embedding_model: str
    embedding_dimensions: int = 1024
    openai_base_url: str
    embedding_timeout_seconds: float = 180.0
    # Bearer token for the embeddings endpoint; unset or blank sends no header.
    embedding_api_key: SecretStr | None = None

    @field_validator("embedding_dimensions")
    @classmethod
    def validate_embedding_dimensions(cls, value: int) -> int:
        if value != 1024:
            raise ValueError(
                "EMBEDDING_DIMENSIONS must equal 1024 (the column dimension). "
                f"Got {value}. To use a different dimension, create a migration "
                "to ALTER the vector columns first."
            )
        return value


def make_settings_loader[SettingsT: BaseSettings](settings_cls: type[SettingsT]) -> Callable[[], SettingsT]:
    """Build the cached zero-arg settings loader used as `get_settings`.

    BaseSettings resolves required fields from the environment at runtime;
    the cast presents the class constructor as a zero-arg factory for static
    checking.
    """

    class _SettingsFactory(Protocol):
        def __call__(self) -> SettingsT: ...

    settings_factory = cast(_SettingsFactory, settings_cls)

    @lru_cache
    def get_settings() -> SettingsT:
        return settings_factory()

    return get_settings
