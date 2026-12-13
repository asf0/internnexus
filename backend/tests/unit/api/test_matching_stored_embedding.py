from __future__ import annotations

from types import SimpleNamespace
from typing import cast
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.api import matching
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
