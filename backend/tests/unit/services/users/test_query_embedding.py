"""Resume embedding signature and query prefix wiring."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services.users import query_embedding


def _patch_settings(monkeypatch: pytest.MonkeyPatch, model: str, prefix: str) -> None:
    settings = SimpleNamespace(
        embedding_model=model,
        embedding_dimensions=1024,
        openai_base_url="http://embed.test/v1",
        embedding_timeout_seconds=1.0,
        embedding_query_prefix=prefix,
    )
    monkeypatch.setattr(query_embedding, "get_settings", lambda: settings)


def test_signature_without_prefix_is_the_model_name(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_settings(monkeypatch, "qwen3-embedding-4b", "")
    assert query_embedding.resume_embedding_signature() == "qwen3-embedding-4b"


def test_signature_changes_with_the_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_settings(monkeypatch, "qwen3-embedding-4b", "Instruct: a\nQuery: ")
    first = query_embedding.resume_embedding_signature()
    _patch_settings(monkeypatch, "qwen3-embedding-4b", "Instruct: b\nQuery: ")
    second = query_embedding.resume_embedding_signature()

    assert first.startswith("qwen3-embedding-4b+q")
    assert first != second
    assert len(first) <= 120  # user_resumes.embedding_model is String(120)


def test_query_embedding_service_sends_the_configured_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_settings(monkeypatch, "qwen3-embedding-4b", "Instruct: a\nQuery: ")
    service = query_embedding.QueryEmbeddingService()
    assert service._service._query_prefix == "Instruct: a\nQuery: "


def test_query_embedding_service_sends_embedding_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Resume and search-query embeddings authenticate with EMBEDDING_API_KEY."""
    from pydantic import SecretStr

    _patch_settings(monkeypatch, "qwen3-embedding-4b", "")
    query_embedding.get_settings().embedding_api_key = SecretStr("abc")  # type: ignore[attr-defined]
    service = query_embedding.QueryEmbeddingService()
    assert service._service._headers == {"Authorization": "Bearer abc"}


def test_query_embedding_service_without_key_sends_no_header(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_settings(monkeypatch, "qwen3-embedding-4b", "")
    service = query_embedding.QueryEmbeddingService()
    assert service._service._headers == {}


def test_settings_read_embedding_api_key_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.infra.config import Settings

    monkeypatch.setenv("EMBEDDING_API_KEY", "from-env")
    assert Settings().embedding_api_key is not None  # type: ignore[call-arg]
    assert Settings().embedding_api_key.get_secret_value() == "from-env"  # type: ignore[call-arg, union-attr]
