from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from internnexus_core.jobs import DEFAULT_BOARD_STALE_DAYS, DEFAULT_MATCHABLE_WITHIN_DAYS
from pydantic import BaseModel, Field, field_validator, model_validator

from pipeline.infra.paths import CONFIG_PATH, runtime_data_dir


class PipelineConfig(BaseModel):
    continuous_interval: int = 3600
    backoff_on_error: int = 300
    max_backoff_multiplier: int = 5
    command_lease_seconds: int = Field(default=86_400, ge=300)
    # Overlap embedding and classification behind ingest so GPU workers stay
    # busy while ATS boards stream in; post-ingest embed/classify still run a
    # final drain pass.
    overlap_ai_with_ingest: bool = True
    overlap_ai_poll_seconds: float = Field(default=15.0, gt=0)


class CleanupConfig(BaseModel):
    chunk_size: int = 5000
    location_cache_max_size: int = 10_000


class IngestConfig(BaseModel):
    # Sliding-window size: most boards per source scheduled or awaiting ingest
    # at once (bounds memory). Live requests are capped by api.fetch_concurrency.
    slug_chunk_size: int = Field(default=50, ge=1)
    upsert_batch_size: int = Field(default=1000, ge=1)
    # A board fetch that returns far fewer jobs than its last known snapshot
    # (rate limit, pagination bug, JS timeout) looks like a mass closure to a
    # one-shot diff. Preserve the snapshot instead of reconciling when the
    # drop exceeds this ratio, but only above suspicious_drop_min_count -
    # below that, normal single-job turnover would trip the ratio constantly.
    suspicious_drop_ratio: float = Field(default=0.5, gt=0, le=1)
    suspicious_drop_min_count: int = Field(default=20, ge=1)
    # A provider-wide 404 (API URL change) looks like every board retiring at
    # once. When more than this fraction of a source's slugs 404 in one run
    # (and the source has at least not_found_source_min_slugs slugs), the
    # source is treated as incomplete: no slug is confirmed retired and no
    # job is deactivated for it.
    not_found_source_ratio: float = Field(default=0.5, gt=0, le=1)
    not_found_source_min_slugs: int = Field(default=10, ge=1)
    # SmartRecruiters needs one detail request per posting. A posting already
    # stored with the same title and release date is not fetched again, except
    # that each run fetches a different ~1/smartrecruiters_refresh_days of them
    # in full, which picks up edits that keep both (on average every N runs,
    # whatever the run schedule). 1 (or 0) fetches every posting on every run.
    # Not applied during the snapshot bootstrap.
    smartrecruiters_refresh_days: int = Field(default=7, ge=0)
    # Rippling also requires one detail request per posting; settled postings
    # with an unchanged title are skipped except for ~1/rippling_refresh_days
    # refreshed per run day. 1 (or 0) fetches every posting on every run.
    rippling_refresh_days: int = Field(default=21, ge=0)
    # Settled empty boards (zero jobs and no pending/carried memberships) are
    # fetched only once they were last verified empty_board_refresh_days ago
    # (up to half of that sooner, by a stable per-slug amount). A skipped board
    # is not verified: it keeps ageing until it is fetched. 1 (or 0) fetches
    # every empty board on every run.
    empty_board_refresh_days: int = Field(default=10, ge=0)
    # Per-source refresh cadence for settled non-empty boards whose snapshot has
    # not changed within source_board_active_window_days (e.g. {"workable": 10}
    # to stay within Cloudflare's ~500 req/hr IP cap), with the same rule as
    # empty boards. Recently changed boards are always fetched on every run.
    source_board_refresh_days: dict[str, int] = Field(default_factory=dict)
    source_board_active_window_days: int = Field(default=1, ge=0)

    @property
    def board_refresh_days_by_source(self) -> dict[str, int]:
        """Refresh cadence of the sources whose settled non-empty boards are not requested on every run."""
        return {source.lower(): days for source, days in self.source_board_refresh_days.items() if days > 1}


class SyncConfig(BaseModel):
    min_total_sighting_ratio: float = Field(default=0.5, gt=0, le=1)
    min_source_sighting_ratio: float = Field(default=0.5, gt=0, le=1)
    min_stale_guard_count: int = Field(default=1000, ge=1)
    min_fetched_to_stale_ratio: float = Field(default=0.5, gt=0)
    sightings_retention_days: int = Field(default=7, ge=1)
    sightings_cleanup_batch_size: int = Field(default=50_000, ge=1)
    # Retention for completed/failed pipeline_runs rows. Kept well above
    # sightings_retention_days so a run's sightings are already pruned before the
    # run itself is removed. Running runs are never deleted. No board is ever
    # retired unless board_stale_runs completed runs fit in this window: 60
    # days fits three runs up to 19 days apart.
    runs_retention_days: int = Field(default=60, ge=1)
    runs_cleanup_batch_size: int = Field(default=10_000, ge=1)
    sync_batch_size: int = Field(default=5000, ge=1)
    # Orphan sweep (repositories/orphan_sweep.py). A board not verified for
    # board_stale_days is retired; jobs on no live board are deactivated,
    # unless that would exceed max_sweep_ratio of active jobs (then only
    # with --allow-large-sweep).
    # A board counts as stale only when it is both unverified for
    # board_stale_days *and* missed the last board_stale_runs completed runs:
    # pipeline runs are manual, so wall-clock age alone would retire every
    # board that fails the first run after a long gap. Both limits
    # start once the board was due (see ingest.source_board_refresh_days).
    sweep_enabled: bool = True
    board_stale_days: int = Field(default=DEFAULT_BOARD_STALE_DAYS, ge=2)
    board_stale_runs: int = Field(default=3, ge=1)
    max_sweep_ratio: float = Field(default=0.05, gt=0, le=1)
    # An ingest in which at least this share of the boards it attempted failed
    # or came back incomplete is recorded as a failed run, not a completed one:
    # it is an outage (network, DNS, a blocked IP), and a "completed" run would
    # count towards board_stale_runs and age every board towards retirement.
    max_failed_board_ratio: float = Field(default=0.9, gt=0, le=1)
    sweep_batch_size: int = Field(default=5000, ge=1)
    # Share of fetched boards that must have succeeded before the snapshot
    # bootstrap is handed over to per-board reconciliation.
    bootstrap_min_board_coverage: float = Field(default=0.8, gt=0, le=1)


class EmbeddingsConfig(BaseModel):
    batch_size: int = 64
    # Rolling window of batches in flight (stages/embeddings/embed_stage.py),
    # capped by the DB pool since each batch holds a connection while it embeds.
    parallel_batches: int = 8
    api_batch_size: int = 32  # texts per embed_many() call; raise to reduce API round-trips
    # The matching query filters candidates to this recency window (jobs with
    # no posted_at are retained). Embedding older jobs is wasted work: the
    # backend drops them after vector retrieval, so they never rank.
    matchable_within_days: int = Field(default=DEFAULT_MATCHABLE_WITHIN_DAYS, ge=1)


class ApiConfig(BaseModel):
    fetch_concurrency: int = 8
    slug_404_cooldown_hours: int = 24


class ClassifyConfig(BaseModel):
    commit_batch_size: int = Field(default=200, ge=1)
    # Runs in which the LLM may reject a job's current title/description
    # before classify stops sending it. Transport errors do not count.
    max_attempts: int = Field(default=3, ge=1, le=32766)  # column is SMALLINT
    # Minimum calibrated softmax confidence for the local embedding+title
    # classifier to accept a prediction without escalating to the LLM.
    local_confidence_threshold: float = Field(default=0.80, ge=0.0, le=1.0)


class RetryConfig(BaseModel):
    db_max_attempts: int = Field(default=3, ge=1)
    db_base_delay_seconds: float = Field(default=0.5, gt=0)
    db_max_delay_seconds: float = Field(default=4.0, gt=0)


class HealthCheckConfig(BaseModel):
    enabled: bool = True
    timeout: int = 10


def _default_logs_dir() -> Path:
    return (runtime_data_dir() / "logs").resolve()


class LoggingConfig(BaseModel):
    """Filesystem logging paths, resolved relative to the runtime data directory.

    The runtime data directory honours ``$DATA_DIR`` (``/app/data`` in the
    container, a persistent volume), so the logs survive ``run --rm``. The
    former base, the directory above the repository, is ``/`` inside the
    image and was not writable.
    """

    logs_dir: Path = Field(default_factory=_default_logs_dir)

    @field_validator("logs_dir", mode="before")
    @classmethod
    def resolve_logs_dir(cls, value: str | Path) -> Path:
        path = Path(value).expanduser()
        if path.is_absolute():
            return path.resolve()
        return (runtime_data_dir() / path).resolve()


class Config(BaseModel):
    pipeline: PipelineConfig = Field(default_factory=PipelineConfig)
    api: ApiConfig = Field(default_factory=ApiConfig)
    ingest: IngestConfig = Field(default_factory=IngestConfig)
    sync: SyncConfig = Field(default_factory=SyncConfig)
    cleanup: CleanupConfig = Field(default_factory=CleanupConfig)
    embeddings: EmbeddingsConfig = Field(default_factory=EmbeddingsConfig)
    classify: ClassifyConfig = Field(default_factory=ClassifyConfig)
    retry: RetryConfig = Field(default_factory=RetryConfig)
    health_check: HealthCheckConfig = Field(default_factory=HealthCheckConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)

    @model_validator(mode="after")
    def _boards_are_refreshed_before_they_are_stale(self) -> Config:
        """A skipped empty board would look dead to the orphan sweep, and any other would keep closed jobs for long."""
        slowest = max([self.ingest.empty_board_refresh_days, *self.ingest.source_board_refresh_days.values()])
        if slowest >= self.sync.board_stale_days:
            raise ValueError(
                f"ingest.empty_board_refresh_days and ingest.source_board_refresh_days must be below "
                f"sync.board_stale_days ({self.sync.board_stale_days})"
            )
        return self


__all__ = ["CONFIG_PATH", "Config", "get_config"]


@lru_cache
def get_config() -> Config:
    if not CONFIG_PATH.exists():
        return Config()

    with open(CONFIG_PATH, "r") as f:
        data = yaml.safe_load(f) or {}

    return Config(**data)
