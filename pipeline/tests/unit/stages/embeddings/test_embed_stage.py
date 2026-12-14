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


def test_progress_is_derived_from_the_initial_estimate_without_querying(caplog):
    with caplog.at_level("INFO"):
        embed_stage._log_progress(1000, 250, 10, 40)
    assert "250 embedded, 10 errors, 40 skipped, ~700 remaining" in caplog.text


def test_progress_never_goes_negative_and_handles_a_missing_estimate(caplog):
    with caplog.at_level("INFO"):
        embed_stage._log_progress(100, 120, 0, 0)
        embed_stage._log_progress(None, 5, 0, 0)
    assert "~0 remaining" in caplog.text
    assert "unknown remaining" in caplog.text


@pytest.mark.asyncio
async def test_batch_loop_logs_progress_without_recounting(monkeypatch):
    """The exact count is never run inside the batch loop."""

    async def _forbidden(_db):
        raise AssertionError("exact pending count must not run per progress line")

    rounds = iter([True] * (embed_stage.PROGRESS_LOG_EVERY_BATCHES + 1) + [False])

    async def _collect(_db, _sem, _embedder, _batch_size, batch_num, consecutive_empty, _parallel, cursor):
        if not next(rounds):
            return [], batch_num, consecutive_empty, cursor, True

        async def _batch():
            return (50, 0, 0, [])

        return [_batch()], batch_num + 1, 0, cursor, False

    progress: list[tuple] = []
    monkeypatch.setattr(embed_stage, "_get_remaining_count", _forbidden)
    monkeypatch.setattr(embed_stage, "_get_pending_count_estimate", _forbidden)
    monkeypatch.setattr(embed_stage, "_collect_pending_batches", _collect)
    monkeypatch.setattr(embed_stage, "_log_progress", lambda *args: progress.append(args))

    result = await embed_stage._process_batches(
        object(), asyncio.Semaphore(1), object(), 50, 1, pending_estimate=10_000
    )

    assert result[0] == 50 * (embed_stage.PROGRESS_LOG_EVERY_BATCHES + 1)
    assert progress == [(10_000, 50 * embed_stage.PROGRESS_LOG_EVERY_BATCHES, 0, 0)]
