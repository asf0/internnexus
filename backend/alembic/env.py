from __future__ import annotations

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import String, Text, engine_from_config, pool

from app.infra.config import get_settings
from app.infra.db import Base
from app import models  # noqa: F401

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Check for DATABASE_URL environment variable first (used in tests)
# Otherwise use settings from .env file
database_url = os.getenv("DATABASE_URL")
if database_url:
    sync_database_url = database_url.replace("+asyncpg", "+psycopg2")
else:
    settings = get_settings()
    # Use a sync URL for alembic migrations (asyncpg -> psycopg2)
    sync_database_url = settings.resolved_database_url.replace("+asyncpg", "+psycopg2")

# The option store interpolates "%": a percent-encoded password ("p%40ss")
# would otherwise fail here with an interpolation error.
config.set_main_option("sqlalchemy.url", sync_database_url.replace("%", "%%"))

target_metadata = Base.metadata

# Indexes created only by migrations (partial, expression, HNSW and GIN indexes
# the models do not declare). Without this, `alembic revision --autogenerate`
# and `alembic check` propose dropping them. Keep in sync when a migration adds
# an index that is not declared on a model.
MIGRATION_ONLY_INDEXES = frozenset(
    {
        "idx_jobs_active_filters",
        "idx_jobs_active_location_facet",
        "idx_jobs_active_posted_id",
        "idx_jobs_active_sync",
        "idx_jobs_category",
        "idx_jobs_category_posted_id",
        "idx_jobs_city",
        "idx_jobs_company_posted_id",
        "idx_jobs_country",
        "idx_jobs_embedding_hnsw_active",
        "idx_jobs_last_seen",
        "idx_jobs_needs_embedding",
        "idx_jobs_posted_at",
        "idx_jobs_search_vector",
        "idx_jobs_state",
        "idx_jobs_title_words",
        "idx_resumes_embedding_hnsw",
        "ix_applied_jobs_job_id",
        "ix_applied_jobs_user_id",
        "ix_mcp_invocations_tool_invoked_at",
        "ix_pipeline_commands_status_created_at",
        "ix_saved_jobs_job_id",
        "ix_saved_jobs_user_id",
        "ix_sessions_expires_at",
    }
)


def include_object(object_, name, type_, reflected, compare_to):
    """Skip database-only indexes that are intentionally absent from the models."""
    if type_ == "index" and reflected and compare_to is None and name in MIGRATION_ONLY_INDEXES:
        return False
    return True


def compare_type(context, inspected_column, metadata_column, inspected_type, metadata_type):
    """Treat unbounded VARCHAR (String) and TEXT as the same type."""
    if isinstance(inspected_type, Text) and type(metadata_type) is String and metadata_type.length is None:
        return False
    return None


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        include_object=include_object,
        compare_type=compare_type,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_object=include_object,
            compare_type=compare_type,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
