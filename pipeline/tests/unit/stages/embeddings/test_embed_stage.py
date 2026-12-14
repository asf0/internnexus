"""Embedding step orchestration: how batch outcomes end the step."""

from __future__ import annotations

import asyncio

import pytest
from internnexus_core.embedding import EmbeddingAuthError, EmbeddingError

from pipeline.stages.embeddings import embed_stage


def test_auth_error_in_any_batch_stops_the_step():
    auth = EmbeddingAuthError("401")
    with pytest.raises(EmbeddingAuthError) as info:
        embed_stage._process_results([(1, 0, 0, []), auth], [], 50)
    assert info.value is auth


def test_auth_error_wins_over_cancellation_in_the_same_round():
    with pytest.raises(EmbeddingAuthError):
        embed_stage._process_results([asyncio.CancelledError(), EmbeddingAuthError("403")], [], 50)


def test_other_batch_exceptions_are_logged_not_raised():
    assert embed_stage._process_results([EmbeddingError("boom", retryable=True)], [], 50) is False
    assert embed_stage._process_results([asyncio.CancelledError()], [], 50) is True


def test_unusable_api_key_fails_the_step_instead_of_skipping(monkeypatch):
    def _bad_service():
        raise EmbeddingAuthError("EMBEDDING_API_KEY contains characters that cannot be sent")

    monkeypatch.setattr(embed_stage, "EmbeddingService", _bad_service)
    with pytest.raises(EmbeddingAuthError):
        embed_stage._initialize_embedder()


def test_other_init_failures_still_skip(monkeypatch):
    def _broken_service():
        raise RuntimeError("missing setting")

    monkeypatch.setattr(embed_stage, "EmbeddingService", _broken_service)
    assert embed_stage._initialize_embedder() is None
