from __future__ import annotations

from types import SimpleNamespace
from typing import cast
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.api import matching
from app.services.users import query_embedding
from app.models import UserResume


def test_stored_profile_embedding_decrypt_failure_is_http_500(monkeypatch) -> None:
    def boom(_ciphertext: str) -> str:
        raise matching.ResumeProcessingError("Failed to decrypt stored resume text")

    monkeypatch.setattr(matching, "decrypt_resume_text", boom)
    resume = SimpleNamespace(
        user_id=uuid4(), resume_embedding=[0.1, 0.2], encrypted_resume_text="garbage"
    )

    with pytest.raises(HTTPException) as exc_info:
        matching._stored_profile_embedding(cast(UserResume, resume))

    assert exc_info.value.status_code == 500
    assert "upload again" in exc_info.value.detail


def _settings(prefix: str) -> SimpleNamespace:
    return SimpleNamespace(embedding_model="qwen3-embedding-4b", embedding_dimensions=1024, embedding_query_prefix=prefix)


def test_resume_embedded_before_the_query_prefix_is_reembedded(monkeypatch) -> None:
    settings = _settings("Instruct: x\nQuery: ")
    monkeypatch.setattr(matching, "get_settings", lambda: settings)
    monkeypatch.setattr(query_embedding, "get_settings", lambda: settings)
    old = SimpleNamespace(embedding_model="qwen3-embedding-4b", embedding_dim=1024, resume_embedding=[0.1])

    assert matching._profile_resume_needs_reembed(cast(UserResume, old)) is True


def test_resume_with_current_signature_is_not_reembedded(monkeypatch) -> None:
    settings = _settings("Instruct: x\nQuery: ")
    monkeypatch.setattr(matching, "get_settings", lambda: settings)
    monkeypatch.setattr(query_embedding, "get_settings", lambda: settings)
    current = SimpleNamespace(
        embedding_model=matching.resume_embedding_signature(), embedding_dim=1024, resume_embedding=[0.1]
    )

    assert matching._profile_resume_needs_reembed(cast(UserResume, current)) is False
