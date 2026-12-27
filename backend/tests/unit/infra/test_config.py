from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.infra.config import Settings


def _settings_kwargs(**overrides: object) -> dict[str, object]:
    values: dict[str, object] = {
        "postgres_db": "test_db",
        "postgres_user": "test",
        "postgres_password": "test",
        "postgres_host": "localhost",
        "postgres_port": 5432,
        "embedding_model": "qwen3-embedding-4b",
        "openai_base_url": "http://localhost:8080/v1",
        "auth_secret": "x" * 32,
        "gh_client_id": "",
        "gh_client_secret": "",
        "google_client_id": "",
        "google_client_secret": "",
    }
    values.update(overrides)
    return values


def test_redis_url_defaults_to_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("REDIS_URL", raising=False)
    settings = Settings(_env_file=None, **_settings_kwargs())  # type: ignore[call-arg]
    assert settings.redis_url == ""


def test_database_pool_defaults_are_conservative() -> None:
    settings = Settings(**_settings_kwargs())

    assert settings.db_pool_size == 5
    assert settings.db_max_overflow == 5


def test_db_statement_cache_size_defaults_to_none() -> None:
    settings = Settings(**_settings_kwargs())

    assert settings.db_statement_cache_size is None


def test_db_statement_cache_size_can_be_overridden() -> None:
    settings = Settings(**_settings_kwargs(db_statement_cache_size=0))

    assert settings.db_statement_cache_size == 0


def test_blank_optional_env_values_coerce_to_defaults(tmp_path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "POSTGRES_DB=test_db",
                "POSTGRES_USER=test",
                "POSTGRES_PASSWORD=test",
                "POSTGRES_HOST=localhost",
                "POSTGRES_PORT=5432",
                "EMBEDDING_MODEL=qwen3-embedding-4b",
                "OPENAI_BASE_URL=http://localhost:8080/v1",
                f"AUTH_SECRET={'x' * 32}",
                "DB_STATEMENT_CACHE_SIZE=",
                "TRUST_PROXY_HEADERS=",
                "ENABLE_API_DOCS=   ",
                "BENCHMARK_COUNTERS_ENABLED=",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    settings = Settings(_env_file=str(env_file))  # type: ignore[call-arg]

    assert settings.db_statement_cache_size is None
    assert settings.trust_proxy_headers is False
    assert settings.enable_api_docs is False
    assert settings.benchmark_counters_enabled is False


@pytest.mark.parametrize(
    ("field", "value"),
    [("db_pool_size", 0), ("db_pool_size", 51), ("db_max_overflow", -1), ("db_max_overflow", 51)],
)
def test_database_pool_limits_reject_unsafe_values(field: str, value: int) -> None:
    with pytest.raises(ValidationError):
        Settings(**_settings_kwargs(**{field: value}))


def test_jwt_expiration_must_be_positive() -> None:
    with pytest.raises(ValidationError, match="at least 1"):
        Settings(**_settings_kwargs(jwt_expiration_hours=0))


def test_oauth_providers_are_disabled_when_not_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for env_key in (
        "GH_CLIENT_ID",
        "GH_CLIENT_SECRET",
        "GOOGLE_CLIENT_ID",
        "GOOGLE_CLIENT_SECRET",
    ):
        monkeypatch.delenv(env_key, raising=False)
    kwargs = _settings_kwargs()
    for key in ("gh_client_id", "gh_client_secret", "google_client_id", "google_client_secret"):
        kwargs.pop(key, None)

    settings = Settings(_env_file=None, **kwargs)  # type: ignore[call-arg]

    assert settings.gh_client_id == ""
    assert settings.gh_client_secret == ""
    assert settings.google_client_id == ""
    assert settings.google_client_secret == ""


@pytest.mark.parametrize(
    "overrides",
    [
        {"gh_client_id": "github-client-id"},
        {"google_client_secret": "google-secret"},
    ],
)
def test_oauth_provider_configuration_requires_complete_pairs(overrides: dict[str, str]) -> None:
    with pytest.raises(ValidationError, match="complete client ID/secret pairs"):
        Settings(**_settings_kwargs(**overrides))


def test_oauth_provider_configuration_accepts_complete_pair() -> None:
    settings = Settings(
        **_settings_kwargs(gh_client_id="github-client-id", gh_client_secret="github-secret")
    )
    assert settings.gh_client_id == "github-client-id"


def test_match_weights_must_sum_to_one() -> None:
    with pytest.raises(ValidationError, match="must sum to 1.0"):
        Settings(**_settings_kwargs(match_weight_semantic=0.9, match_weight_skill_title=0.9))


@pytest.mark.parametrize("value", [-0.1, 1.1, float("inf"), float("nan")])
def test_match_weights_reject_out_of_range_and_non_finite(value: float) -> None:
    with pytest.raises(ValidationError):
        Settings(**_settings_kwargs(match_weight_semantic=value))


@pytest.mark.parametrize("field", ["match_rerank_pool", "match_fallback_count"])
def test_match_pool_and_fallback_must_be_positive(field: str) -> None:
    with pytest.raises(ValidationError):
        Settings(**_settings_kwargs(**{field: 0}))


def test_embedding_query_prefix_defaults_to_qwen_resume_instruction() -> None:
    prefix = Settings(**_settings_kwargs()).embedding_query_prefix
    assert prefix.startswith("Instruct: ")
    assert prefix.endswith("\nQuery: ")


def test_embedding_query_prefix_reads_literal_backslash_n_as_newline() -> None:
    settings = Settings(**_settings_kwargs(embedding_query_prefix="Instruct: x\\nQuery: "))
    assert settings.embedding_query_prefix == "Instruct: x\nQuery: "


def test_embedding_query_prefix_can_be_disabled() -> None:
    assert Settings(**_settings_kwargs(embedding_query_prefix="")).embedding_query_prefix == ""


def test_proxy_trust_requires_a_valid_allowlist() -> None:
    with pytest.raises(ValidationError, match="TRUSTED_PROXY_IPS is empty"):
        Settings(**_settings_kwargs(trust_proxy_headers=True, trusted_proxy_ips=""))
    with pytest.raises(ValidationError, match="invalid entry"):
        Settings(**_settings_kwargs(trust_proxy_headers=True, trusted_proxy_ips="172.16.0.0/12,nope"))

    settings = Settings(**_settings_kwargs(trust_proxy_headers=True, trusted_proxy_ips="172.16.0.0/12"))
    assert settings.trusted_proxy_ips == "172.16.0.0/12"
    # Without trust the allowlist is irrelevant and may stay empty.
    assert Settings(**_settings_kwargs(trust_proxy_headers=False, trusted_proxy_ips="")).trust_proxy_headers is False


def test_previous_resume_keys_are_validated_and_split() -> None:
    from cryptography.fernet import Fernet

    first, second = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    settings = Settings(**_settings_kwargs(resume_encryption_keys_previous=f" {first} , {second},"))

    assert settings.previous_resume_encryption_keys == [first, second]
    assert Settings(**_settings_kwargs()).previous_resume_encryption_keys == []
    with pytest.raises(ValidationError, match="entry 2 is not a valid Fernet key"):
        Settings(**_settings_kwargs(resume_encryption_keys_previous=f"{first},not-a-key"))


def test_auth_secret_may_be_absent_but_never_weak() -> None:
    """The MCP server runs without it; the API checks for it at startup."""
    settings = Settings(**_settings_kwargs(auth_secret=""))

    with pytest.raises(RuntimeError, match="AUTH_SECRET is required"):
        settings.require_auth_secret()
    with pytest.raises(RuntimeError, match="IP_HASH_SECRET or AUTH_SECRET"):
        _ = settings.resolved_ip_hash_secret
    assert Settings(**_settings_kwargs(auth_secret="", ip_hash_secret="k" * 32)).resolved_ip_hash_secret == "k" * 32
    with pytest.raises(ValidationError, match="at least 32 characters"):
        Settings(**_settings_kwargs(auth_secret="short"))
    assert Settings(**_settings_kwargs()).require_auth_secret() == "x" * 32
