from __future__ import annotations

from cryptography.fernet import Fernet
from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import SettingsConfigDict

from internnexus_core.config import PostgresSettingsMixin, make_settings_loader

from app.infra.paths import ENV_FILE
from app.infra.trusted_networks import parse_trusted_networks


def split_fernet_keys(raw: str) -> list[str]:
    """Split a comma-separated list of Fernet keys, dropping blanks."""
    return [key.strip() for key in raw.split(",") if key.strip()]


class Settings(PostgresSettingsMixin):
    db_pool_size: int = 5
    db_max_overflow: int = 5
    db_statement_cache_size: int | None = None

    # Embedding configuration
    embedding_model: str
    embedding_dimensions: int = 1024
    openai_base_url: str
    embedding_timeout_seconds: float = 180.0
    # Bearer token for the embeddings endpoint (resume and query embeddings);
    # unset or blank sends no Authorization header.
    embedding_api_key: SecretStr | None = None
    # Prepended to resume text before embedding. Qwen3-Embedding is asymmetric:
    # queries carry a task instruction, documents (jobs) do not. Measured on
    # production jobs, it lifted title-to-job retrieval from 34.7% to 42.9%.
    # Must match the embedding model; set it empty for a symmetric model. A
    # literal "\n" in the env value is read as a newline.
    embedding_query_prefix: str = (
        "Instruct: Given a candidate's resume, retrieve job postings that match "
        "the candidate's skills and experience\nQuery: "
    )

    # Auth/JWT configuration
    auth_secret: str = ""
    jwt_algorithm: str = "HS256"
    jwt_expiration_hours: int = 24
    app_name: str = "InternNexus API"
    # A provider is enabled only when its complete client ID/secret pair exists.
    gh_client_id: str = ""
    gh_client_secret: str = ""
    google_client_id: str = ""
    google_client_secret: str = ""

    # Redis configuration (optional; in-memory TTL cache is used when empty)
    redis_url: str = ""

    # Proxy trust for rate limiting and IP tracking behind tunnels/load balancers
    trust_proxy_headers: bool = False
    trusted_proxy_ips: str = ""

    # Resume encryption (Fernet key, base64-encoded)
    # When set, new resumes are encrypted with this key while legacy blobs
    # encrypted with the AUTH_SECRET-derived key remain decryptable.
    resume_encryption_key: str = ""
    # Earlier RESUME_ENCRYPTION_KEY values (comma-separated), used only to
    # decrypt. Rotation: move the current key here, set a new current key,
    # run app.rotate_resumes --apply, then empty this again.
    resume_encryption_keys_previous: str = ""

    # Serve /docs, /redoc and /openapi.json. Off by default: every backend
    # route is reachable from the internet through the frontend's /api
    # rewrite, and the schema lists the whole admin surface. Set
    # ENABLE_API_DOCS=true for local development.
    enable_api_docs: bool = False

    # Dedicated HMAC key for pseudonymizing client IPs in click analytics.
    # Falls back to auth_secret when unset so that rotating the JWT signing
    # secret does not break correlation of historical IP hashes.
    ip_hash_secret: str = ""

    # Private frontend endpoint used after public job-detail writes commit.
    frontend_internal_url: str = ""
    job_cache_revalidation_secret: str = ""

    # Disabled by default. Exposes process-local cache benchmark counters only
    # to an authenticated loopback endpoint.
    benchmark_counters_enabled: bool = False
    benchmark_counters_secret: str = ""

    # Hybrid match scoring weights. The four weights are combined per candidate
    # in hybrid_match_score and must sum to ~1.0 (validated below).
    # Semantic (resume<->job embedding cosine) dominates; the rest are tie-breakers:
    # skill/title keyword overlap, work-mode preference fit, and posting recency.
    match_weight_semantic: float = Field(default=0.70, ge=0.0, le=1.0, allow_inf_nan=False)
    match_weight_skill_title: float = Field(default=0.15, ge=0.0, le=1.0, allow_inf_nan=False)
    match_weight_work_mode: float = Field(default=0.08, ge=0.0, le=1.0, allow_inf_nan=False)
    match_weight_recency: float = Field(default=0.07, ge=0.0, le=1.0, allow_inf_nan=False)
    # Number of nearest-neighbour candidates pulled for re-ranking, and the
    # fallback result count used when no candidate clears the score threshold.
    match_rerank_pool: int = Field(default=1000, ge=1)
    match_fallback_count: int = Field(default=20, ge=1)

    # Retention window for the mcp_invocations analytics table. Rows older than
    # this are removed by the `app.prune_analytics` maintenance command.
    mcp_invocation_retention_days: int = 90

    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @field_validator("db_statement_cache_size", mode="before")
    @classmethod
    def _blank_statement_cache_size_is_none(cls, value: object) -> object:
        # A blank ``DB_STATEMENT_CACHE_SIZE=`` in .env must use the default None.
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("trust_proxy_headers", "enable_api_docs", "benchmark_counters_enabled", mode="before")
    @classmethod
    def _blank_optional_bool_is_false(cls, value: object) -> object:
        # Blank boolean entries in .env (e.g. ``TRUST_PROXY_HEADERS=`` from
        # .env.example) must fall back to False instead of failing startup.
        if isinstance(value, str) and not value.strip():
            return False
        return value

    @field_validator("embedding_query_prefix")
    @classmethod
    def _decode_query_prefix_newlines(cls, value: str) -> str:
        # .env and compose cannot carry a real newline easily.
        return value.replace("\\n", "\n")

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

    @field_validator("jwt_expiration_hours")
    @classmethod
    def validate_jwt_expiration(cls, value: int) -> int:
        if value < 1:
            raise ValueError("jwt_expiration_hours must be at least 1")
        return value

    @field_validator("auth_secret")
    @classmethod
    def validate_auth_secret_strength(cls, v: str) -> str:
        # Empty is allowed here so processes that never sign or verify logins
        # (the MCP server) can run without holding the secret. The API refuses
        # to start without it (app.main), and every use goes through
        # require_auth_secret / the checks next to each use.
        if v and len(v) < 32:
            raise ValueError("auth_secret must be at least 32 characters for security")
        return v

    @field_validator("resume_encryption_key")
    @classmethod
    def validate_resume_encryption_key(cls, v: str) -> str:
        if not v:
            return v
        try:
            Fernet(v.encode())
        except Exception as exc:
            raise ValueError(
                "RESUME_ENCRYPTION_KEY must be a valid Fernet key "
                "(base64-encoded 32-byte key). Generate with: "
                "python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""
            ) from exc
        return v

    @field_validator("resume_encryption_keys_previous")
    @classmethod
    def validate_previous_resume_keys(cls, v: str) -> str:
        for position, key in enumerate(split_fernet_keys(v), start=1):
            try:
                Fernet(key.encode())
            except Exception as exc:
                raise ValueError(
                    f"RESUME_ENCRYPTION_KEYS_PREVIOUS entry {position} is not a valid Fernet key"
                ) from exc
        return v

    @property
    def previous_resume_encryption_keys(self) -> list[str]:
        return split_fernet_keys(self.resume_encryption_keys_previous)

    @model_validator(mode="after")
    def validate_trusted_proxies(self) -> "Settings":
        """Refuse proxy trust without a usable allowlist.

        Trusting forwarded headers from every source lets any caller pick its
        own rate-limit key and logged address, so a typo in TRUSTED_PROXY_IPS
        must stop the process instead of silently trusting everyone.
        """
        if not self.trust_proxy_headers:
            return self
        try:
            networks = parse_trusted_networks(self.trusted_proxy_ips)
        except ValueError as exc:
            raise ValueError(f"TRUSTED_PROXY_IPS contains an invalid entry: {exc}") from exc
        if not networks:
            raise ValueError(
                "TRUST_PROXY_HEADERS is enabled but TRUSTED_PROXY_IPS is empty; "
                "list the proxy addresses or CIDRs to trust (for example 172.16.0.0/12)"
            )
        return self

    @property
    def resolved_ip_hash_secret(self) -> str:
        """HMAC key for IP pseudonymization; falls back to auth_secret when unset."""
        secret = self.ip_hash_secret or self.auth_secret
        if not secret:
            # An empty HMAC key would make the pseudonyms trivially reversible.
            raise RuntimeError("IP_HASH_SECRET or AUTH_SECRET must be set to pseudonymize client IPs")
        return secret

    def require_auth_secret(self) -> str:
        """The login signing secret, or a startup-style error when it is not configured."""
        if not self.auth_secret:
            raise RuntimeError("AUTH_SECRET is required")
        return self.auth_secret

    @model_validator(mode="after")
    def validate_match_weights_sum(self) -> "Settings":
        total = (
            self.match_weight_semantic
            + self.match_weight_skill_title
            + self.match_weight_work_mode
            + self.match_weight_recency
        )
        if abs(total - 1.0) > 1e-6:
            raise ValueError(
                "Match scoring weights (MATCH_WEIGHT_SEMANTIC, MATCH_WEIGHT_SKILL_TITLE, "
                f"MATCH_WEIGHT_WORK_MODE, MATCH_WEIGHT_RECENCY) must sum to 1.0; got {total}"
            )
        return self

    @model_validator(mode="after")
    def validate_oauth_provider_pairs(self) -> "Settings":
        providers = (
            ("GitHub", self.gh_client_id, self.gh_client_secret),
            ("Google", self.google_client_id, self.google_client_secret),
        )
        incomplete = [
            name
            for name, client_id, client_secret in providers
            if bool(client_id.strip()) != bool(client_secret.strip())
        ]
        if incomplete:
            names = ", ".join(incomplete)
            raise ValueError(
                f"OAuth providers require complete client ID/secret pairs: {names}"
            )
        return self


get_settings = make_settings_loader(Settings)
