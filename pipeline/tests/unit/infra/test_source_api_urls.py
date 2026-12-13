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
