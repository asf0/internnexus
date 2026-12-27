"""Embedding step orchestration: how batch outcomes end the step."""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

import pytest
from internnexus_core.embedding import EmbeddingAuthError, EmbeddingError

from pipeline.stages.embeddings import embed_stage
from pipeline.stages.embeddings.batch_records import BatchResult


def test_auth_error_in_any_batch_stops_the_step():
    auth = EmbeddingAuthError("401")
    with pytest.raises(EmbeddingAuthError) as info:
        embed_stage._process_results([(1, 0, 0, []), auth])
    assert info.value is auth


def test_auth_error_wins_over_cancellation_in_the_same_round():
    with pytest.raises(EmbeddingAuthError):
        embed_stage._process_results([asyncio.CancelledError(), EmbeddingAuthError("403")])


def test_other_batch_exceptions_are_logged_not_raised():
    assert embed_stage._process_results([EmbeddingError("boom", retryable=True)]) is False
    assert embed_stage._process_results([asyncio.CancelledError()]) is True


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


def _id_source(batches: int, batch_size: int = 50):
    """Fake ``_fetch_job_ids_batch``: ``batches`` batches of sequential IDs, then nothing."""
    ids = [uuid.UUID(int=i + 1) for i in range(batches * batch_size)]
    fetches: list[uuid.UUID | None] = []

    async def _fetch(_db, size, after_id=None):
        fetches.append(after_id)
        start = 0 if after_id is None else ids.index(after_id) + 1
        return ids[start : start + size]

    return _fetch, fetches


@pytest.mark.asyncio
async def test_batch_loop_logs_progress_without_recounting(monkeypatch):
    """The exact count is never run inside the batch loop."""

    async def _forbidden(_db):
        raise AssertionError("exact pending count must not run per progress line")

    batches = embed_stage.PROGRESS_LOG_EVERY_BATCHES + 1
    fetch, _ = _id_source(batches)

    async def _batch(_sem, job_ids, _embedder, _batch_num, retry_attempt=0):
        return BatchResult(len(job_ids), 0, 0, [])

    progress: list[tuple] = []
    monkeypatch.setattr(embed_stage, "_get_remaining_count", _forbidden)
    monkeypatch.setattr(embed_stage, "_get_pending_count_estimate", _forbidden)
    monkeypatch.setattr(embed_stage, "_fetch_job_ids_batch", fetch)
    monkeypatch.setattr(embed_stage, "_process_with_semaphore", _batch)
    monkeypatch.setattr(embed_stage, "_log_progress", lambda *args: progress.append(args))

    result = await embed_stage._process_batches(
        object(), asyncio.Semaphore(1), object(), 50, 1, pending_estimate=10_000
    )

    assert result[0] == 50 * batches
    assert progress == [(10_000, 50 * embed_stage.PROGRESS_LOG_EVERY_BATCHES, 0, 0)]


@pytest.mark.asyncio
async def test_step_ends_when_the_estimate_is_positive_but_nothing_is_fetchable(monkeypatch):
    """Rows counted by the cheap estimate but filtered by the fetch don't keep the step spinning."""
    fetches: list[int] = []

    async def _no_candidates(_db, _batch_size, after_id=None):
        fetches.append(1)
        return []

    monkeypatch.setattr(embed_stage, "_fetch_job_ids_batch", _no_candidates)

    result = await embed_stage._process_batches(object(), asyncio.Semaphore(2), object(), 50, 2, pending_estimate=5)

    assert result[:3] == (0, 0, 0)
    assert len(fetches) == 1


@pytest.mark.asyncio
async def test_a_slow_batch_does_not_hold_back_the_others(monkeypatch):
    """A new batch starts as soon as any finishes, not when the whole round does."""
    fetch, _ = _id_source(6)
    release_slow = asyncio.Event()
    finished: list[int] = []

    async def _batch(_sem, job_ids, _embedder, batch_num, retry_attempt=0):
        if batch_num == 1:
            await release_slow.wait()
        finished.append(batch_num)
        if len(finished) == 5:
            release_slow.set()
        return BatchResult(len(job_ids), 0, 0, [])

    monkeypatch.setattr(embed_stage, "_fetch_job_ids_batch", fetch)
    monkeypatch.setattr(embed_stage, "_process_with_semaphore", _batch)

    result = await asyncio.wait_for(
        embed_stage._process_batches(object(), asyncio.Semaphore(2), object(), 50, 2), timeout=5
    )

    # Batches 2-6 all ran while batch 1 was still pending; fixed rounds of two
    # would have deadlocked waiting for batch 1 before fetching batch 3.
    assert finished == [2, 3, 4, 5, 6, 1]
    assert result[0] == 300


@pytest.mark.asyncio
async def test_window_bounds_batches_in_flight(monkeypatch):
    fetch, _ = _id_source(10)
    running = 0
    peak = 0

    async def _batch(_sem, job_ids, _embedder, _batch_num, retry_attempt=0):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        running -= 1
        return BatchResult(len(job_ids), 0, 0, [])

    monkeypatch.setattr(embed_stage, "_fetch_job_ids_batch", fetch)
    monkeypatch.setattr(embed_stage, "_process_with_semaphore", _batch)

    result = await embed_stage._process_batches(object(), asyncio.Semaphore(3), object(), 50, 3)

    assert result[0] == 500
    assert peak == 3


@pytest.mark.asyncio
async def test_auth_error_cancels_the_batches_still_running(monkeypatch):
    fetch, _ = _id_source(4)
    cancelled: list[int] = []

    async def _batch(_sem, job_ids, _embedder, batch_num, retry_attempt=0):
        if batch_num == 1:
            raise EmbeddingAuthError("401")
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.append(batch_num)
            raise
        return BatchResult(len(job_ids), 0, 0, [])

    monkeypatch.setattr(embed_stage, "_fetch_job_ids_batch", fetch)
    monkeypatch.setattr(embed_stage, "_process_with_semaphore", _batch)

    with pytest.raises(EmbeddingAuthError):
        await asyncio.wait_for(embed_stage._process_batches(object(), asyncio.Semaphore(3), object(), 50, 3), timeout=5)

    assert sorted(cancelled) == [2, 3]


@pytest.mark.asyncio
async def test_full_retry_queue_stops_new_batches_but_drains_running_ones(monkeypatch):
    fetch, fetches = _id_source(100)

    async def _batch(_sem, job_ids, _embedder, _batch_num, retry_attempt=0):
        await asyncio.sleep(0)
        failed = [(job_id, EmbeddingError("timeout", retryable=True)) for job_id in job_ids]
        return BatchResult(0, 0, 0, failed)

    monkeypatch.setattr(embed_stage, "_fetch_job_ids_batch", fetch)
    monkeypatch.setattr(embed_stage, "_process_with_semaphore", _batch)

    result = await embed_stage._process_batches(object(), asyncio.Semaphore(2), object(), 50, 2)

    limit = 50 * 2 * embed_stage.MAX_RETRY_QUEUE_MULTIPLIER
    retry_queue = result[3]
    assert limit <= len(retry_queue) <= limit + 50
    assert len(fetches) == len(retry_queue) // 50


@pytest.mark.asyncio
async def test_cancelling_the_step_cancels_and_awaits_running_batches(monkeypatch):
    fetch, _ = _id_source(4)
    started = 0
    all_started = asyncio.Event()
    cancelled: list[int] = []

    async def _batch(_sem, job_ids, _embedder, batch_num, retry_attempt=0):
        nonlocal started
        started += 1
        if started == 3:
            all_started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.append(batch_num)
            raise
        return BatchResult(len(job_ids), 0, 0, [])

    monkeypatch.setattr(embed_stage, "_fetch_job_ids_batch", fetch)
    monkeypatch.setattr(embed_stage, "_process_with_semaphore", _batch)

    step = asyncio.create_task(embed_stage._process_batches(object(), asyncio.Semaphore(3), object(), 50, 3))
    await asyncio.wait_for(all_started.wait(), timeout=5)
    step.cancel()
    with pytest.raises(asyncio.CancelledError):
        await step

    assert sorted(cancelled) == [1, 2, 3]


def test_parallelism_is_capped_by_the_db_pool(monkeypatch, caplog):
    monkeypatch.setattr(embed_stage, "get_settings", lambda: SimpleNamespace(db_pool_size=5, db_max_overflow=5))
    with caplog.at_level("WARNING"):
        assert embed_stage._bounded_parallelism(8) == 8
    assert "exceeds the DB pool" not in caplog.text
    with caplog.at_level("WARNING"):
        assert embed_stage._bounded_parallelism(20) == 8  # pool 10 - cursor - run lock
    assert "exceeds the DB pool" in caplog.text
    assert embed_stage._bounded_parallelism(0) == 1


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


@pytest.mark.asyncio
async def test_stop_event_starts_no_new_batch_and_skips_the_retry_queue(monkeypatch):
    stop = asyncio.Event()
    fetched: list[int] = []
    processed: list[int] = []

    async def _fetch(_db, _size, after_id=None):
        fetched.append(1)
        return [uuid.uuid4()]  # an endless backlog

    async def _process(_semaphore, _ids, _embedder, batch_num):
        processed.append(batch_num)
        stop.set()  # ingest finished while this batch was running
        return (1, 0, 0, [(uuid.uuid4(), EmbeddingError("slow down", retryable=True))])

    monkeypatch.setattr(embed_stage, "_fetch_job_ids_batch", _fetch)
    monkeypatch.setattr(embed_stage, "_process_with_semaphore", _process)

    success, errors, skipped, retry_queue, _ = await embed_stage._process_batches(
        None, asyncio.Semaphore(1), None, 10, 1, stop_event=stop
    )

    assert processed == [1]
    assert len(fetched) == 1
    assert success == 1
    assert len(retry_queue) == 1  # handed back, not retried inline


@pytest.mark.asyncio
async def test_stop_event_is_forwarded_and_skips_retries(monkeypatch):
    stop = asyncio.Event()
    stop.set()
    seen = {}

    async def _estimate(_db):
        return 5

    async def _batches(*_args, **kwargs):
        seen.update(kwargs)
        return 2, 1, 0, [(uuid.uuid4(), "rate_limit", "x", 0)], False

    async def _retries(*_args, **_kwargs):
        raise AssertionError("retries must be deferred after a stop request")

    monkeypatch.setattr(embed_stage, "_get_pending_count_estimate", _estimate)
    monkeypatch.setattr(embed_stage, "_process_batches", _batches)
    monkeypatch.setattr(embed_stage, "_handle_retries", _retries)
    monkeypatch.setattr(embed_stage, "_bounded_parallelism", lambda n: n)

    result = await embed_stage._run_embedding_pipeline(
        None, None, 10, 2, log_exact_remaining=False, quiet_when_empty=True, stop_event=stop
    )

    assert result == (2, 1)
    assert seen["stop_event"] is stop


@pytest.mark.asyncio
async def test_generate_embeddings_forwards_options_directly(monkeypatch):
    calls = []

    async def _run(db, embedder, batch_size, parallel_batches, **extra):
        calls.append(extra)
        return 0, 0

    class _Ctx:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *_a):
            return None

    monkeypatch.setattr(embed_stage, "_initialize_embedder", lambda: object())
    monkeypatch.setattr(embed_stage, "_run_embedding_pipeline", _run)
    monkeypatch.setattr(embed_stage, "AsyncSessionLocal", _Ctx)
    stop = asyncio.Event()

    await embed_stage.generate_embeddings()
    await embed_stage.generate_embeddings(stop_event=stop, log_exact_remaining=False, quiet_when_empty=True)

    assert calls == [
        {"log_exact_remaining": True, "quiet_when_empty": False, "stop_event": None},
        {"log_exact_remaining": False, "quiet_when_empty": True, "stop_event": stop},
    ]


@pytest.mark.asyncio
async def test_mid_run_error_logs_partial_progress_and_failed_log_path(monkeypatch, caplog):
    fetch, _ = _id_source(2, batch_size=10)
    progress: list[tuple] = []

    async def _estimate(_db):
        return 100

    async def _batch(_sem, _job_ids, _embedder, batch_num, retry_attempt=0):
        if batch_num == 1:
            return BatchResult(10, 2, 1, [])
        raise EmbeddingAuthError("401")

    monkeypatch.setattr(embed_stage, "_get_pending_count_estimate", _estimate)
    monkeypatch.setattr(embed_stage, "_fetch_job_ids_batch", fetch)
    monkeypatch.setattr(embed_stage, "_process_with_semaphore", _batch)
    monkeypatch.setattr(embed_stage, "_bounded_parallelism", lambda _n: 1)
    monkeypatch.setattr(embed_stage, "_log_progress", lambda *args: progress.append(args))
    monkeypatch.setattr(embed_stage, "_get_failed_jobs_log_path", lambda: "/tmp/failed_jobs.jsonl")

    with caplog.at_level("INFO"):
        with pytest.raises(EmbeddingAuthError):
            await embed_stage._run_embedding_pipeline(object(), object(), batch_size=10, parallel_batches=1)

    assert progress == [(100, 10, 2, 1)]
    assert "Failed jobs logged to: /tmp/failed_jobs.jsonl" in caplog.text


@pytest.mark.asyncio
async def test_cancelled_batches_skip_retries_and_exact_count(monkeypatch):
    async def _estimate(_db):
        return 10

    async def _batches(*_args, **_kwargs):
        return 3, 0, 0, [(uuid.uuid4(), "rate_limit", "429", 0)], True

    async def _forbidden(*_args, **_kwargs):
        raise AssertionError("must not run after cancelled batches")

    monkeypatch.setattr(embed_stage, "_get_pending_count_estimate", _estimate)
    monkeypatch.setattr(embed_stage, "_process_batches", _batches)
    monkeypatch.setattr(embed_stage, "_handle_retries", _forbidden)
    monkeypatch.setattr(embed_stage, "_log_final_stats", _forbidden)
    monkeypatch.setattr(embed_stage, "_bounded_parallelism", lambda n: n)

    success, errors = await embed_stage._run_embedding_pipeline(object(), object(), batch_size=10, parallel_batches=1)
    assert (success, errors) == (3, 0)


def test_accumulate_results_keeps_permanent_and_db_errors_alongside_retryable_failures():
    from internnexus_core.embedding import RateLimitError

    retry_queue: list = []
    batch = BatchResult(
        5,
        2,
        0,
        [(uuid.uuid4(), RateLimitError("429")), (uuid.uuid4(), RateLimitError("429"))],
    )
    success, errors, skipped = embed_stage._accumulate_results([batch], 0, 0, 0, retry_queue, 10)
    assert (success, errors, skipped) == (5, 2, 0)
    assert len(retry_queue) == 2


def test_batch_embedder_logs_skipped_entries_directly_via_skipped_logger(monkeypatch):
    from pipeline.stages.embeddings import batch_embedder

    assert not hasattr(batch_embedder, "_append_jsonl_batch")
    logged: list[list[dict]] = []
    monkeypatch.setattr(batch_embedder._skipped_logger, "log_many", lambda entries: logged.append(list(entries)))
    job = SimpleNamespace(id=uuid.uuid4(), company="Acme", title="Intern", description_text="short")

    jobs_in_db, texts, skipped = batch_embedder._prepare_job_texts([job])  # type: ignore[list-item]

    assert jobs_in_db == []
    assert texts == []
    assert len(skipped) == 1
    assert len(logged) == 1
    assert logged[0][0]["reason"] == "too_short"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("initial_count", "batch_result", "retry_queue_size", "retry_result", "expected"),
    [
        (0, (0, 0, 0), 0, (0, 0, 0), (0, 0, 0, 0)),
        (2, (1, 0, 1), 0, (0, 0, 0), (1, 0, 1, 0)),
        (2, (1, 0, 0), 1, (1, 0, 0), (2, 0, 0, 1)),
        (2, (1, 1, 0), 0, (0, 0, 0), (1, 1, 0, 0)),
    ],
    ids=["empty_queue", "skipped_jobs_counted", "retryable_then_success", "permanent_failure"],
)
async def test_run_embedding_pipeline_aggregates_batch_and_retry_counts(
    initial_count, batch_result, retry_queue_size, retry_result, expected, monkeypatch
):
    retry_queue = [(uuid.uuid4(), "embedding_error", "temporary", 0) for _ in range(retry_queue_size)]
    observed: dict[str, int] = {"retried": 0, "parallelism": 0}
    remaining = iter([initial_count, 0])

    async def get_remaining(_db):
        return next(remaining, 0)

    async def process_batches(
        _db,
        semaphore,
        _embedder,
        _batch_size,
        _parallel_batches,
        pending_estimate=None,
        stop_event=None,
        quiet_when_empty=False,
        counters=None,
    ):
        del stop_event, quiet_when_empty, counters
        observed["pending_estimate"] = pending_estimate or 0
        observed["parallelism"] = semaphore._value
        return (*batch_result, list(retry_queue), False)

    async def process_retries(*_args, **_kwargs):
        observed["retried"] = retry_queue_size
        return (*retry_result, [])

    async def log_final_stats(_db, success, errors, skipped):
        observed["final_skipped"] = skipped

    monkeypatch.setattr(embed_stage, "_get_pending_count_estimate", get_remaining)
    monkeypatch.setattr(embed_stage, "_process_batches", process_batches)
    monkeypatch.setattr(embed_stage, "_process_retry_queue", process_retries)
    monkeypatch.setattr(embed_stage, "_log_final_stats", log_final_stats)

    success, errors = await embed_stage._run_embedding_pipeline(object(), object(), batch_size=3, parallel_batches=2)

    exp_success, exp_errors, exp_skipped, exp_retried = expected
    assert (success, errors, observed.get("final_skipped", 0), observed["retried"]) == (
        exp_success,
        exp_errors,
        exp_skipped,
        exp_retried,
    )
    if initial_count:
        assert observed["parallelism"] == 2
        assert observed["pending_estimate"] == initial_count


@pytest.mark.asyncio
async def test_exhausted_retry_is_counted_once_by_pipeline(monkeypatch) -> None:
    job_id = uuid.uuid4()
    remaining = [(job_id, "embedding_error", "unavailable", 2)]
    final_log_calls: list[list[tuple]] = []

    async def process_retries(*_args, **_kwargs):
        return 0, 0, 0, remaining

    async def log_exhausted(queue, _db):
        final_log_calls.append(queue)
        return len(queue)

    monkeypatch.setattr(embed_stage, "_process_retry_queue", process_retries)
    monkeypatch.setattr(embed_stage, "_log_exhausted_retries", log_exhausted)

    result = await embed_stage._handle_retries(
        remaining,
        embedder=object(),
        db=object(),
        semaphore=asyncio.Semaphore(1),
        batch_size=1,
        total_success=0,
        total_errors=0,
        total_skipped=0,
    )

    assert result == (0, 1, 0)
    assert final_log_calls == [remaining]
