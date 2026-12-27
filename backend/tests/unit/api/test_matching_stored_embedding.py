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


class _FakeDb:
    """Records the order of rollback/commit calls relative to the embed call."""

    def __init__(self, reloaded: object | None) -> None:
        self.events: list[str] = []
        self._reloaded = reloaded

    async def rollback(self) -> None:
        self.events.append("rollback")

    async def commit(self) -> None:
        self.events.append("commit")

    async def get(self, _model: object, _key: object) -> object | None:
        self.events.append("get")
        return self._reloaded


def _patch_embedder(monkeypatch, db: _FakeDb, *, fail: bool = False) -> None:
    class _Embedder:
        async def embed(self, _text: str) -> list[float]:
            db.events.append("embed")
            if fail:
                raise RuntimeError("provider down")
            return [0.5, 0.25]

    monkeypatch.setattr(matching, "QueryEmbeddingService", _Embedder)
    monkeypatch.setattr(matching, "decrypt_resume_text", lambda _ciphertext: "resume text")
    monkeypatch.setattr(matching, "resume_embedding_signature", lambda: "sig")


def _resume(encrypted: str = "cipher") -> SimpleNamespace:
    return SimpleNamespace(id=uuid4(), user_id=uuid4(), encrypted_resume_text=encrypted, resume_embedding=None)


@pytest.mark.asyncio
async def test_release_connection_reads_the_id_before_ending_the_transaction() -> None:
    db = _FakeDb(None)
    expected_id = uuid4()

    class _TrackedUser:
        @property
        def id(self):
            if "rollback" in db.events:
                raise AssertionError("id was read after rollback")
            db.events.append("read_id")
            return expected_id

    assert await matching._release_connection(db, _TrackedUser()) == expected_id  # type: ignore[arg-type]
    assert db.events == ["read_id", "rollback"]


@pytest.mark.asyncio
async def test_reembed_holds_no_transaction_during_the_provider_call(monkeypatch) -> None:
    stale = _resume()
    reloaded = _resume()
    db = _FakeDb(reloaded)
    _patch_embedder(monkeypatch, db)

    text, embedding = await matching._reembed_profile_resume(db, cast(UserResume, stale), stale.user_id)  # type: ignore[arg-type]

    assert (text, embedding) == ("resume text", [0.5, 0.25])
    assert db.events == ["rollback", "embed", "get", "commit"]
    # The freshly loaded row is the one updated, not the expired instance.
    assert reloaded.resume_embedding == [0.5, 0.25]
    assert reloaded.status == "ready"
    assert stale.resume_embedding is None


@pytest.mark.asyncio
async def test_reembed_does_not_save_an_embedding_for_a_replaced_resume(monkeypatch) -> None:
    stale = _resume("old cipher")
    replaced = _resume("new cipher")
    db = _FakeDb(replaced)
    _patch_embedder(monkeypatch, db)

    with pytest.raises(HTTPException) as exc_info:
        await matching._reembed_profile_resume(db, cast(UserResume, stale), stale.user_id)  # type: ignore[arg-type]

    assert exc_info.value.status_code == 409
    assert replaced.resume_embedding is None
    assert "commit" not in db.events


@pytest.mark.asyncio
async def test_reembed_provider_failure_marks_the_reloaded_row(monkeypatch) -> None:
    stale = _resume()
    reloaded = _resume()
    db = _FakeDb(reloaded)
    _patch_embedder(monkeypatch, db, fail=True)

    with pytest.raises(HTTPException) as exc_info:
        await matching._reembed_profile_resume(db, cast(UserResume, stale), stale.user_id)  # type: ignore[arg-type]

    assert exc_info.value.status_code == 503
    assert reloaded.status == "error"
    assert db.events == ["rollback", "embed", "get", "commit"]


def _cached_match(job_id, title: str) -> dict[str, object]:
    from datetime import datetime, timezone

    return {
        "job_id": str(job_id),
        "score": 0.8,
        "match_percentage": 80.0,
        "title": title,
        "company": "Example",
        "location": "Remote",
        "apply_url": "https://example.com/apply",
        "description_html": "<p>Description</p>",
        "posted_at": datetime.now(timezone.utc).isoformat(),
    }


class _SessionCache:
    def __init__(self, data: list[dict[str, object]] | None) -> None:
        self.data = data
        self.reads = 0

    async def get_all_matches(self, _user_id, _session_id):
        self.reads += 1
        return self.data


@pytest.mark.asyncio
async def test_saved_only_filters_the_whole_session_before_pagination() -> None:
    ids = [uuid4() for _ in range(60)]
    cache = _SessionCache([_cached_match(job_id, f"Job {index}") for index, job_id in enumerate(ids)])
    saved = {ids[3], ids[45], ids[59]}  # two of them beyond the first page of 20

    matches = await matching._filtered_session_matches(cache, uuid4(), "s", saved_job_ids=saved)  # type: ignore[arg-type]

    assert [match.job_id for match in matches] == [ids[3], ids[45], ids[59]]
    assert cache.reads == 1
    everything = await matching._filtered_session_matches(cache, uuid4(), "s", saved_job_ids=None)  # type: ignore[arg-type]
    assert len(everything) == 60
    nothing = await matching._filtered_session_matches(cache, uuid4(), "s", saved_job_ids=set())  # type: ignore[arg-type]
    assert nothing == []


@pytest.mark.asyncio
async def test_missing_session_is_404() -> None:
    with pytest.raises(HTTPException) as exc_info:
        await matching._filtered_session_matches(_SessionCache(None), uuid4(), "gone")  # type: ignore[arg-type]

    assert exc_info.value.status_code == 404
