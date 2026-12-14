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
