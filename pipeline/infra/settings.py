from __future__ import annotations


from pydantic import SecretStr, ValidationInfo, field_validator
from pydantic_settings import SettingsConfigDict

from internnexus_core.config import PostgresSettingsMixin, make_settings_loader
from pipeline.infra.paths import ENV_FILE


_DEFAULT_URLS: dict[str, str] = {
    "greenhouse_api_url": "https://boards-api.greenhouse.io/v1/boards",
    "lever_api_url": "https://api.lever.co/v0/postings",
    "ashby_api_url": "https://api.ashbyhq.com/posting-api/job-board",
    "lever_eu_api_url": "https://api.eu.lever.co/v0/postings",
    "recruitee_api_url": "https://{slug}.recruitee.com/api/offers",
    "workable_api_url": "https://apply.workable.com/api/v1/widget/accounts",
    "rippling_api_url": "https://api.rippling.com/platform/api/ats/v1/board",
    "smartrecruiters_api_url": "https://api.smartrecruiters.com/v1/companies",
}


class Settings(PostgresSettingsMixin):
    db_pool_size: int = 2
    db_max_overflow: int = 2

    embedding_model: str
    embedding_dimensions: int = 1024
    openai_base_url: str
    embedding_timeout_seconds: float = 180.0
    # Bearer token for the embeddings endpoint; unset or blank sends no header.
    embedding_api_key: SecretStr | None = None
    openai_classification_url: str | None = None

    classification_model: str | None = None
    classification_timeout_seconds: float = 90.0
    classification_max_concurrent: int = 4
    classification_batch_size: int = 20
    classification_temperature: float = 0.0
    classification_openai_max_tokens: int = 64
    classification_openai_batch_min_tokens: int = 256
    classification_openai_batch_tokens_per_job: int = 48
    classification_parse_retry_attempts: int = 2
    # Sends ``chat_template_kwargs.enable_thinking=false``. Reasoning models
    # (Qwen4, LFM3, MiniCPM5) ignore the prompt's ``/no_think`` and spend the
    # whole token budget reasoning, so every answer comes back empty. Off by
    # default: endpoints that reject unknown request fields keep working.
    classification_disable_thinking: bool = False
    # Bearer token for the classification endpoint; unset sends no header.
    classification_api_key: SecretStr | None = None
    # Mode A local classifier: runs on Qwen3 embeddings + titles before escalating
    # low-confidence or unembedded jobs to the LLM.
    classification_local_enabled: bool = True
    classification_local_model_path: str | None = None
    classification_local_confidence_threshold: float | None = None

    # Every source defaults to its public endpoint, so deployments need no env
    # var for it. A blank value (e.g. a `${X:-}` compose passthrough) falls back
    # to the default (see ``_blank_url_uses_default``).
    greenhouse_api_url: str = _DEFAULT_URLS["greenhouse_api_url"]
    lever_api_url: str = _DEFAULT_URLS["lever_api_url"]
    # Lever's EU data centre serves a disjoint set of boards (jobs.eu.lever.co).
    lever_eu_api_url: str = _DEFAULT_URLS["lever_eu_api_url"]
    # Recruitee is per-company subdomain; ``{slug}`` is substituted.
    recruitee_api_url: str = _DEFAULT_URLS["recruitee_api_url"]
    workable_api_url: str = _DEFAULT_URLS["workable_api_url"]
    rippling_api_url: str = _DEFAULT_URLS["rippling_api_url"]
    smartrecruiters_api_url: str = _DEFAULT_URLS["smartrecruiters_api_url"]
    ashby_api_url: str = _DEFAULT_URLS["ashby_api_url"]
    # Only the health check reads these (no adapter ingests Simplify lists), and
    # there is no documented stable endpoint to default to, so blank means
    # "not configured" and the check skips them.
    simplify_jobs_intern_url: str = ""
    simplify_jobs_new_grad_url: str = ""

    # Private frontend endpoint used after public job-detail writes commit.
    frontend_internal_url: str = ""
    job_cache_revalidation_secret: str = ""

    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @field_validator(*_DEFAULT_URLS)
    @classmethod
    def _blank_url_uses_default(cls, value: str, info: ValidationInfo) -> str:
        # An empty env var (e.g. a `${X:-}` compose passthrough) must not turn
        # every fetch into a request for "/<slug>".
        url = value.strip().rstrip("/") or _DEFAULT_URLS[info.field_name or ""]
        if info.field_name == "recruitee_api_url" and "{slug}" not in url:
            raise ValueError("recruitee_api_url must contain {slug} (Recruitee boards are per-company subdomains)")
        return url

    @field_validator("simplify_jobs_intern_url", "simplify_jobs_new_grad_url")
    @classmethod
    def _strip_optional_url(cls, value: str) -> str:
        return value.strip()

    @field_validator("classification_disable_thinking", mode="before")
    @classmethod
    def _blank_disable_thinking_is_false(cls, value: object) -> object:
        # A blank ``CLASSIFICATION_DISABLE_THINKING=`` in .env must not stop the
        # whole pipeline from loading its settings.
        if isinstance(value, str) and not value.strip():
            return False
        return value

    @field_validator("classification_local_enabled", mode="before")
    @classmethod
    def _blank_local_enabled_is_true(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return True
        return value

    @field_validator("classification_local_model_path", mode="before")
    @classmethod
    def _blank_local_model_path_is_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("classification_local_confidence_threshold", mode="before")
    @classmethod
    def _blank_local_threshold_is_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("classification_local_confidence_threshold")
    @classmethod
    def validate_local_confidence_threshold(cls, value: float | None) -> float | None:
        if value is not None and not 0.0 <= value <= 1.0:
            raise ValueError("classification_local_confidence_threshold must be between 0.0 and 1.0")
        return value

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

    @field_validator("classification_batch_size")
    @classmethod
    def validate_classification_batch_size(cls, value: int) -> int:
        if not 1 <= value <= 50:
            raise ValueError("classification_batch_size must be between 1 and 50")
        return value

    @field_validator("embedding_dimensions")
    @classmethod
    def validate_embedding_dimensions(cls, value: int) -> int:
        if value != 1024:
            raise ValueError(
                "embedding_dimensions must equal 1024 (the column dimension); "
                "create a migration before changing it"
            )
        return value

    @property
    def resolved_classification_model(self) -> str:
        model = self.classification_model
        if not model:
            raise ValueError("classification model not configured (set CLASSIFICATION_MODEL)")
        return model


get_settings = make_settings_loader(Settings)
