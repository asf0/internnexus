"""Retry-queue behaviour for the embedding stage."""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest

from pipeline.stages.embeddings import retry_handler
from pipeline.stages.embeddings.batch_records import classify_failures
from internnexus_core.embedding import EmbeddingError


@pytest.mark.asyncio
async def test_retry_backoff_includes_jitter(monkeypatch):
    retry_job_id = uuid4()
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    async def fake_process(*_args, **_kwargs):
        return 0, 0, 0, []

    monkeypatch.setattr(retry_handler, "_process_with_semaphore", fake_process)

    await retry_handler._process_retry_queue(
        [(retry_job_id, "transient", "failed", 0)],
        embedder=object(),
        db=object(),
        semaphore=asyncio.Semaphore(1),
        batch_size=1,
        sleep=fake_sleep,
        random_value=lambda: 0.5,
    )

    assert sleeps == [2.25]


def test_classify_failures_preserves_uuid_job_ids():
    job_id = uuid4()

    retryable, permanent = classify_failures([(job_id, EmbeddingError("temporary", retryable=True))])

    assert retryable[0][0] == job_id
    assert permanent == set()


@pytest.mark.asyncio
async def test_exhausted_retryable_failures_are_not_skip_marked(monkeypatch):
    from types import SimpleNamespace

    job_id = uuid4()

    async def _fetch(_db, ids):
        return [SimpleNamespace(id=i, company="Acme", title="T") for i in ids]

    class _Db:
        async def execute(self, *a, **k):
            raise AssertionError("must not write a skip marker for transient exhaustion")

    monkeypatch.setattr(retry_handler, "_fetch_jobs_by_ids", _fetch)
    monkeypatch.setattr(retry_handler, "_log_failed_job", lambda *a, **k: None)

    assert await retry_handler._log_exhausted_retries([(job_id, "rate_limit", "429", 2)], _Db()) == 1


@pytest.mark.asyncio
async def test_retry_queue_accumulates_across_batches(monkeypatch):
    ids = [uuid4(), uuid4()]

    async def fake_sleep(_d):
        return None

    async def fake_process(_sem, batch_ids, *_a, **_k):
        return 0, 0, 0, [(batch_ids[0], EmbeddingError("t", retryable=True))]

    monkeypatch.setattr(retry_handler, "_process_with_semaphore", fake_process)
    _, _, _, remaining = await retry_handler._process_retry_queue(
        [(i, "x", "m", 0) for i in ids],
        embedder=object(),
        db=object(),
        semaphore=asyncio.Semaphore(1),
        batch_size=1,
        sleep=fake_sleep,
    )
    assert {item[0] for item in remaining} == set(ids)


@pytest.mark.asyncio
async def test_auth_error_during_retries_stops_instead_of_logging_jobs(monkeypatch):
    """A key revoked mid-run surfaces from the retry queue too; nothing is logged per job."""
    from internnexus_core.embedding import EmbeddingAuthError
    from pipeline.stages.embeddings import embed_stage

    async def fake_sleep(_delay: float) -> None:
        return None

    async def fake_process(*_args, **_kwargs):
        raise EmbeddingAuthError("401")

    exhausted: list[object] = []

    async def fake_exhausted(*args, **_kwargs):
        exhausted.append(args)
        return 0

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(retry_handler, "_process_with_semaphore", fake_process)
    monkeypatch.setattr(embed_stage, "_log_exhausted_retries", fake_exhausted)

    with pytest.raises(EmbeddingAuthError):
        await embed_stage._handle_retries(
            [(uuid4(), "transient", "failed", 0)],
            embedder=object(),
            db=object(),
            semaphore=asyncio.Semaphore(1),
            batch_size=1,
            parallel_batches=1,
            total_success=0,
            total_errors=0,
            total_skipped=0,
        )
    assert exhausted == []


@pytest.mark.parametrize(("retry_after", "delay"), [("7", 7.0), ("86400", 60.0)])
def test_retry_after_is_honoured_up_to_a_ceiling(retry_after, delay):
    queue = [(uuid4(), "rate_limit", f"rate limited. Retry-After: {retry_after}", 0)]
    assert retry_handler._retry_delay(queue, 1, lambda: 0.0) == delay


@pytest.mark.asyncio
async def test_retry_queue_preserves_permanent_errors_when_later_batches_have_retryable_failures(monkeypatch):
    from internnexus_core.embedding import RateLimitError

    ids = [uuid4(), uuid4(), uuid4(), uuid4()]
    outcomes = iter(
        [
            (0, 2, 0, []),
            (0, 0, 0, [(ids[2], RateLimitError("429")), (ids[3], RateLimitError("429"))]),
            (2, 0, 0, []),
        ]
    )

    async def fake_sleep(_d):
        return None

    async def fake_process(*_a, **_k):
        return next(outcomes)

    monkeypatch.setattr(retry_handler, "_process_with_semaphore", fake_process)
    success, errors, skipped, remaining = await retry_handler._process_retry_queue(
        [(i, "rate_limit", "429", 0) for i in ids],
        embedder=object(),
        db=object(),
        semaphore=asyncio.Semaphore(1),
        batch_size=2,
        sleep=fake_sleep,
    )

    assert (success, errors, skipped, remaining) == (2, 2, 0, [])


@pytest.mark.asyncio
async def test_retry_queue_succeeds_on_retry(monkeypatch) -> None:
    job_id = uuid4()

    async def no_sleep(_delay: float) -> None:
        return None

    async def process(*_args: object, **_kwargs: object) -> tuple[int, int, int, list]:
        return 1, 0, 0, []

    monkeypatch.setattr(retry_handler, "_process_with_semaphore", process)

    result = await retry_handler._process_retry_queue(
        [(job_id, "embedding_error", "temporary", 0)],
        embedder=object(),
        db=object(),
        semaphore=asyncio.Semaphore(1),
        batch_size=1,
        sleep=no_sleep,
    )

    assert result == (1, 0, 0, [])


@pytest.mark.asyncio
async def test_exhausted_retry_remains_queued_for_single_final_log(monkeypatch) -> None:
    job_id = uuid4()
    failure = EmbeddingError("still unavailable", retryable=True)
    permanent_logs: list[object] = []

    async def no_sleep(_delay: float) -> None:
        return None

    async def process(*_args: object, **_kwargs: object):
        return 0, 0, 0, [(job_id, failure)]

    monkeypatch.setattr(retry_handler, "_process_with_semaphore", process)
    monkeypatch.setattr(retry_handler, "_log_failed_job", lambda *args, **kwargs: permanent_logs.append((args, kwargs)))

    result = await retry_handler._process_retry_queue(
        [(job_id, "embedding_error", "temporary", 0)],
        embedder=object(),
        db=object(),
        semaphore=asyncio.Semaphore(1),
        batch_size=1,
        sleep=no_sleep,
    )

    assert result[:3] == (0, 0, 0)
    assert result[3] == [(job_id, "embedding_error", "still unavailable", 2)]
    assert permanent_logs == []
