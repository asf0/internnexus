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


@pytest.mark.asyncio
async def test_step_ends_when_the_estimate_is_positive_but_nothing_is_fetchable(monkeypatch):
    """Rows counted by the cheap estimate but filtered by the fetch don't keep the step spinning."""
    fetches: list[int] = []

    async def _no_candidates(_db, _batch_size, after_id=None, excluded_ids=None):
        fetches.append(1)
        return []

    monkeypatch.setattr(embed_stage, "_fetch_job_ids_batch", _no_candidates)

    result = await embed_stage._process_batches(object(), asyncio.Semaphore(2), object(), 50, 2, pending_estimate=5)

    assert result[:3] == (0, 0, 0)
    assert len(fetches) <= embed_stage.MAX_EMPTY_BATCHES


@pytest.mark.asyncio
async def test_failed_step_skips_the_slow_exact_count(monkeypatch):
    async def _estimate(_db):
        return 10

    async def _fail(*_args, **_kwargs):
        raise EmbeddingAuthError("401")

    async def _forbidden(*_args, **_kwargs):
        raise AssertionError("exact count must not run on a failing step")

    monkeypatch.setattr(embed_stage, "_get_pending_count_estimate", _estimate)
    monkeypatch.setattr(embed_stage, "_process_batches", _fail)
    monkeypatch.setattr(embed_stage, "_log_final_stats", _forbidden)

    with pytest.raises(EmbeddingAuthError):
        await embed_stage._run_embedding_pipeline(object(), object(), batch_size=50, parallel_batches=2)
