"""Tests for the defaulted ATS API URL settings."""

from __future__ import annotations

import pytest

from pipeline.infra.settings import _DEFAULT_URLS, Settings

_EU_DEFAULT = "https://api.eu.lever.co/v0/postings"


def _settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "postgres_db": "test_db",
        "postgres_user": "test",
        "postgres_password": "test",
        "postgres_host": "localhost",
        "postgres_port": 5432,
        "embedding_model": "qwen3-embedding-4b",
        "openai_base_url": "http://localhost:8080/v1",
        "greenhouse_api_url": "http://localhost/greenhouse",
        "lever_api_url": "http://localhost/lever",
        "ashby_api_url": "http://localhost/ashby",
        "simplify_jobs_intern_url": "http://localhost/intern",
        "simplify_jobs_new_grad_url": "http://localhost/new-grad",
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for field in _DEFAULT_URLS:
        monkeypatch.delenv(field.upper(), raising=False)


def test_lever_eu_url_defaults_to_lever_eu_api() -> None:
    assert _settings().lever_eu_api_url == _EU_DEFAULT


@pytest.mark.parametrize("blank", ["", "   "])
def test_blank_lever_eu_url_falls_back_to_default(blank: str) -> None:
    assert _settings(lever_eu_api_url=blank).lever_eu_api_url == _EU_DEFAULT


def test_lever_eu_url_override_drops_trailing_slash() -> None:
    assert _settings(lever_eu_api_url="https://eu.example/postings/").lever_eu_api_url == "https://eu.example/postings"


@pytest.mark.parametrize("field", sorted(_DEFAULT_URLS))
def test_every_defaulted_url_survives_a_blank_env_value(field: str) -> None:
    settings = _settings(**{field: ""})
    assert getattr(settings, field) == _DEFAULT_URLS[field]
    assert getattr(settings, field).startswith("https://")


def test_recruitee_default_is_a_slug_template() -> None:
    assert _settings().recruitee_api_url.format(slug="acme") == "https://acme.recruitee.com/api/offers"


def test_recruitee_url_override_must_keep_slug_placeholder() -> None:
    with pytest.raises(ValueError, match="slug"):
        _settings(recruitee_api_url="https://acme.recruitee.com/api/offers")


def _bare_settings(**overrides: object) -> Settings:
    """Settings with none of the source URLs given, as on a deployment that sets none."""
    values: dict[str, object] = {
        "postgres_db": "test_db",
        "postgres_user": "test",
        "postgres_password": "test",
        "postgres_host": "localhost",
        "postgres_port": 5432,
        "embedding_model": "qwen3-embedding-4b",
        "openai_base_url": "http://localhost:8080/v1",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type, call-arg]


@pytest.fixture
def _no_source_url_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("GREENHOUSE_API_URL", "LEVER_API_URL", "ASHBY_API_URL", "SIMPLIFY_JOBS_INTERN_URL", "SIMPLIFY_JOBS_NEW_GRAD_URL"):
        monkeypatch.delenv(name, raising=False)


_ORIGINAL_THREE = {
    "greenhouse_api_url": "https://boards-api.greenhouse.io/v1/boards",
    "lever_api_url": "https://api.lever.co/v0/postings",
    "ashby_api_url": "https://api.ashbyhq.com/posting-api/job-board",
}


@pytest.mark.usefixtures("_no_source_url_env")
def test_the_original_three_sources_need_no_env_vars() -> None:
    settings = _bare_settings()
    for field, default in _ORIGINAL_THREE.items():
        assert getattr(settings, field) == default
        assert field in _DEFAULT_URLS


@pytest.mark.usefixtures("_no_source_url_env")
@pytest.mark.parametrize("field", sorted(_ORIGINAL_THREE))
@pytest.mark.parametrize("blank", ["", "   "])
def test_a_blank_original_source_url_falls_back_instead_of_requesting_a_bare_slug(field: str, blank: str) -> None:
    assert getattr(_bare_settings(**{field: blank}), field) == _ORIGINAL_THREE[field]


@pytest.mark.usefixtures("_no_source_url_env")
def test_original_source_url_override_is_kept_without_a_trailing_slash() -> None:
    assert _bare_settings(greenhouse_api_url="https://gh.example/boards/").greenhouse_api_url == "https://gh.example/boards"


@pytest.mark.usefixtures("_no_source_url_env")
def test_simplify_urls_are_optional_and_blank_means_unset() -> None:
    assert _bare_settings().simplify_jobs_intern_url == ""
    assert _bare_settings(simplify_jobs_new_grad_url="  ").simplify_jobs_new_grad_url == ""
    assert _bare_settings(simplify_jobs_intern_url=" https://x.example/i ").simplify_jobs_intern_url == "https://x.example/i"
