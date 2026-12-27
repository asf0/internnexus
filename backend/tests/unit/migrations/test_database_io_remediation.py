"""ORM metadata and PostgreSQL production tuning checks."""

from __future__ import annotations

from app.models import Job, JobBoardSnapshot, PipelineJobSighting, PipelineSyncState
from tests.paths import REPO_ROOT


def test_backend_metadata_includes_sightings_table() -> None:
    table = PipelineJobSighting.__table__
    assert table.name == "pipeline_job_sightings"
    assert set(table.primary_key.columns.keys()) == {"sync_id", "fingerprint"}


def test_board_snapshot_and_sync_state_metadata() -> None:
    snapshot_table = JobBoardSnapshot.__table__
    assert set(snapshot_table.primary_key.columns.keys()) == {"source", "company_slug"}
    assert snapshot_table.c.last_verified_at.nullable is False
    assert PipelineSyncState.__table__.name == "pipeline_sync_state"


def test_embedding_input_hash_column_metadata() -> None:
    assert Job.__table__.c.embedding_input_hash.type.length == 64


def test_production_postgres_tuning() -> None:
    prod_compose = (REPO_ROOT / "deploy" / "compose.prod.yml").read_text()
    dev_compose = (REPO_ROOT / "docker-compose.yml").read_text()
    env_example = (REPO_ROOT / ".env.example").read_text()

    for setting in (
        "shared_buffers=${POSTGRES_SHARED_BUFFERS:-512MB}",
        "effective_cache_size=${POSTGRES_EFFECTIVE_CACHE_SIZE:-2GB}",
        "random_page_cost=${POSTGRES_RANDOM_PAGE_COST:-1.1}",
        "work_mem=${POSTGRES_WORK_MEM:-8MB}",
        "maintenance_work_mem=${POSTGRES_MAINTENANCE_WORK_MEM:-128MB}",
        "wal_buffers=-1",
        "wal_compression=lz4",
        "max_wal_size=${POSTGRES_MAX_WAL_SIZE:-4GB}",
        "min_wal_size=${POSTGRES_MIN_WAL_SIZE:-512MB}",
        "checkpoint_timeout=30min",
        "checkpoint_completion_target=0.9",
        "synchronous_commit=${POSTGRES_SYNCHRONOUS_COMMIT:-off}",
        "jit=off",
        "shared_preload_libraries=pg_stat_statements",
        "track_io_timing=on",
        "track_wal_io_timing=on",
    ):
        assert setting in prod_compose, f"Missing {setting} in deploy/compose.prod.yml"
        assert setting in dev_compose, f"Missing {setting} in docker-compose.yml"

    assert "MCP_PUBLIC_URL=http://localhost:8001" in env_example
    assert "POSTGRES_MAX_WAL_SIZE=4GB" in env_example
    assert "POSTGRES_SYNCHRONOUS_COMMIT=off" in env_example
