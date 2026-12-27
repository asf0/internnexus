"""Unit tests for pipeline/runtime/classify_step.py."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from internnexus_core.embedding import EmbeddingError
from pipeline.runtime.classify_step import ClassifyStepResult, run_classify_step
from pipeline.stages.classification.llm_client import (
    MAX_CONSECUTIVE_FAILURES,
    ClassificationAuthError,
    ClassificationUnavailableError,
)


class _FakeClassifier:
    def __init__(self, classifications):
        self.classifications = classifications
        self.close_called = False

    async def classify_batch_with_reasons(self, inputs):
        results = []
        for i, (title, description) in enumerate(inputs):
            if i < len(self.classifications):
                cat, reason = self.classifications[i]
                results.append((cat, reason))
            else:
                results.append((None, "no_classification"))
        return results

    async def close(self):
        self.close_called = True


def _sql(stmt) -> str:
    from sqlalchemy.dialects import postgresql

    return str(stmt.compile(dialect=postgresql.dialect()))


def _rows(*ids):
    return [MagicMock(id=i, title=f"Job {i}", description_text="d", posted_at=None) for i in ids]


def _db_returning(rows, *, total: int | None = None, extra_batches: list[list] | None = None):
    mock_db = AsyncMock()
    total_res = MagicMock()
    total_res.scalar = MagicMock(return_value=len(rows) if total is None else total)
    batch_results = []
    for batch_rows in [rows, *(extra_batches or [])]:
        res = MagicMock()
        res.all = MagicMock(return_value=batch_rows)
        batch_results.append(res)
    mock_db.execute.side_effect = [
        total_res,
        MagicMock(),  # parked-job count
        *batch_results,
        *[MagicMock() for _ in range(max(len(batch_results) + 2, 3))],
    ]
    mock_db.commit = AsyncMock()
    mock_db.expunge_all = MagicMock()
    return mock_db


@pytest.mark.asyncio
async def test_run_classify_step_empty_uncategorized_jobs():
    """When no uncategorized jobs exist, return zeros."""
    mock_db = _db_returning([])
    fake_classifier = _FakeClassifier([])

    result = await run_classify_step(
        db=mock_db,
        classifier=fake_classifier,
        commit_batch_size=10,
    )

    assert result == ClassifyStepResult(success_count=0, error_count=0, processed_count=0)
    mock_db.commit.assert_not_called()


@pytest.mark.asyncio
async def test_run_classify_step_single_batch_under_commit_size():
    """Single batch under commit_batch_size triggers one commit."""
    mock_db = _db_returning(_rows(1, 2))
    fake_classifier = _FakeClassifier([("software_engineering", "ok"), ("finance", "ok")])

    result = await run_classify_step(
        db=mock_db,
        classifier=fake_classifier,
        commit_batch_size=10,
    )

    assert result == ClassifyStepResult(success_count=2, error_count=0, processed_count=2)
    mock_db.commit.assert_called_once()


@pytest.mark.asyncio
async def test_run_classify_step_multi_batch_over_commit_size():
    """Multi-batch over commit_batch_size triggers multiple commits and honors LIMIT."""
    batch_1 = [
        MagicMock(id=1, title="A", description_text="d1", posted_at=datetime(2026, 1, 2, tzinfo=timezone.utc)),
        MagicMock(id=2, title="B", description_text="d2", posted_at=datetime(2026, 1, 1, tzinfo=timezone.utc)),
    ]
    batch_2 = _rows(3, 4)
    mock_db = _db_returning(batch_1, total=4, extra_batches=[batch_2])
    fake_classifier = _FakeClassifier(
        [
            ("software_engineering", "ok"),
            ("finance", "ok"),
            ("sales", "ok"),
            ("marketing", "ok"),
        ]
    )

    result = await run_classify_step(
        db=mock_db,
        classifier=fake_classifier,
        commit_batch_size=2,
    )

    assert result == ClassifyStepResult(success_count=4, error_count=0, processed_count=4)
    assert mock_db.commit.call_count == 2
    first_stmt = mock_db.execute.await_args_list[2].args[0]
    second_stmt = mock_db.execute.await_args_list[3].args[0]
    first_query = str(first_stmt)
    second_query = str(second_stmt)
    assert "jobs.posted_at DESC NULLS LAST, jobs.id DESC" in first_query
    assert "jobs.posted_at <" in second_query
    assert "jobs.posted_at IS NULL" in second_query
    assert first_stmt._limit_clause is not None and first_stmt._limit_clause.value == 2
    assert second_stmt._limit_clause is not None and second_stmt._limit_clause.value == 2


@pytest.mark.asyncio
async def test_run_classify_step_classifier_returns_none():
    """Classifier returning None counts as error and excludes row from later batches."""
    mock_db = _db_returning(_rows(1, 2))
    fake_classifier = _FakeClassifier([(None, "no_match"), ("software_engineering", "ok")])

    result = await run_classify_step(
        db=mock_db,
        classifier=fake_classifier,
        commit_batch_size=10,
    )

    assert result == ClassifyStepResult(success_count=1, error_count=1, processed_count=2, rejected_count=1)


@pytest.mark.asyncio
async def test_run_classify_step_limit_truncates():
    """Limit parameter truncates total jobs processed."""
    mock_db = _db_returning(_rows(1, 2), total=10)
    fake_classifier = _FakeClassifier([("software_engineering", "ok"), ("finance", "ok")])

    result = await run_classify_step(
        db=mock_db,
        classifier=fake_classifier,
        commit_batch_size=10,
        limit=2,
    )

    assert result == ClassifyStepResult(success_count=2, error_count=0, processed_count=2)


@pytest.mark.asyncio
async def test_run_classify_step_exhausted_rows_after_exclusion():
    """When all uncategorized rows are excluded, loop stops cleanly."""
    mock_db = _db_returning(_rows(1, 2), total=3, extra_batches=[[]])
    fake_classifier = _FakeClassifier([(None, "no_match"), (None, "no_match")])

    result = await run_classify_step(
        db=mock_db,
        classifier=fake_classifier,
        commit_batch_size=10,
    )

    assert result == ClassifyStepResult(success_count=0, error_count=2, processed_count=2, rejected_count=2)
    assert mock_db.execute.call_count == 5


@pytest.mark.asyncio
async def test_run_classify_step_does_not_close_classifier():
    """Classifier lifecycle remains the caller's responsibility."""
    mock_db = _db_returning(_rows(1))
    fake_classifier = _FakeClassifier([("software_engineering", "ok")])

    await run_classify_step(
        db=mock_db,
        classifier=fake_classifier,
        commit_batch_size=10,
    )

    assert fake_classifier.close_called is False


@pytest.mark.asyncio
async def test_rejected_jobs_get_their_failure_count_incremented():
    rows = [
        MagicMock(id=1, title="A", description_text="d1", posted_at=None),
        MagicMock(id=2, title="B", description_text="d2", posted_at=None),
    ]
    mock_db = _db_returning(rows)
    classifier = _FakeClassifier([(None, "no_mappable_token"), ("finance", "ok")])

    await run_classify_step(db=mock_db, classifier=classifier, commit_batch_size=10, max_attempts=3)

    statements = [_sql(call.args[0]) for call in mock_db.execute.call_args_list]
    increments = [sql for sql in statements if "classification_failures=(jobs.classification_failures +" in sql]
    assert len(increments) == 1
    assert "jobs.job_category IS NULL" in increments[0]
    increment_call = next(
        call for call in mock_db.execute.call_args_list if "classification_failures=(" in _sql(call.args[0])
    )
    stmt = increment_call.args[0]
    params = stmt.compile().params
    assert 1 in params.values()  # the rejected job's id; the accepted one (2) is not touched
    assert 2 not in params.values()


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["http_or_timeout_error", "unexpected_error", "empty_response"])
async def test_transport_failures_do_not_count_against_the_job(reason):
    rows = [MagicMock(id=1, title="A", description_text="d1", posted_at=None)]
    mock_db = _db_returning(rows)

    await run_classify_step(db=mock_db, classifier=_FakeClassifier([(None, reason)]), commit_batch_size=10)

    statements = [_sql(call.args[0]) for call in mock_db.execute.call_args_list]
    assert not any("classification_failures=(" in sql for sql in statements)


@pytest.mark.asyncio
async def test_jobs_at_max_attempts_are_neither_counted_nor_selected():
    mock_db = _db_returning([])
    mock_db.execute.side_effect = None
    total = MagicMock()
    total.scalar = MagicMock(return_value=0)
    mock_db.execute.return_value = total

    await run_classify_step(db=mock_db, classifier=_FakeClassifier([]), commit_batch_size=10, max_attempts=5)

    count_stmt = mock_db.execute.call_args_list[0].args[0]
    sql = _sql(count_stmt)
    assert "jobs.job_category IS NULL" in sql
    assert "jobs.classification_failures <" in sql
    assert 5 in count_stmt.compile().params.values()


def test_batch_query_filters_on_max_attempts():
    from pipeline.runtime.classify_step import _batch_query

    stmt = _batch_query(10, None, None, 4)
    assert "jobs.classification_failures <" in _sql(stmt)
    assert 4 in stmt.compile().params.values()


@pytest.mark.asyncio
async def test_a_job_left_out_of_a_batch_reply_does_not_count_against_it():
    rows = [MagicMock(id=1, title="A", description_text="d1", posted_at=None)]
    mock_db = _db_returning(rows)

    await run_classify_step(
        db=mock_db, classifier=_FakeClassifier([(None, "missing_batch_result")]), commit_batch_size=10
    )

    statements = [_sql(call.args[0]) for call in mock_db.execute.call_args_list]
    assert not any("classification_failures=(" in sql for sql in statements)


@pytest.mark.asyncio
async def test_parked_jobs_are_logged(caplog):
    mock_db = AsyncMock()
    total, parked = MagicMock(), MagicMock()
    total.scalar = MagicMock(return_value=0)
    parked.scalar = MagicMock(return_value=7)
    mock_db.execute.side_effect = [total, parked]

    with caplog.at_level("WARNING"):
        await run_classify_step(db=mock_db, classifier=_FakeClassifier([]), commit_batch_size=10, max_attempts=3)

    assert "Skipping 7 uncategorized job(s) the LLM rejected 3 times" in caplog.text
    parked_sql = _sql(mock_db.execute.call_args_list[1].args[0])
    assert "jobs.classification_failures >=" in parked_sql


class _GatedClassifier:
    """Classifier whose groups finish only when the test releases them."""

    def __init__(self):
        self.started: list[str] = []
        self.cancelled: list[str] = []
        self.release: dict[str, asyncio.Event] = {}
        self.two_started = asyncio.Event()

    async def classify_batch_with_reasons(self, inputs):
        first_title = inputs[0][0]
        self.started.append(first_title)
        if len(self.started) == 2:
            self.two_started.set()
        gate = self.release.setdefault(first_title, asyncio.Event())
        try:
            await gate.wait()
        except asyncio.CancelledError:
            self.cancelled.append(first_title)
            raise
        return [("software_engineering", "ok")] * len(inputs)


@pytest.mark.asyncio
async def test_next_group_starts_classifying_before_the_current_one_finishes():
    mock_db = AsyncMock()
    total = MagicMock()
    total.scalar = MagicMock(return_value=4)
    first, second = MagicMock(), MagicMock()
    first.all = MagicMock(return_value=_rows(1, 2))
    second.all = MagicMock(return_value=_rows(3, 4))
    mock_db.execute.side_effect = [total, MagicMock(), first, second, MagicMock(), MagicMock()]
    mock_db.commit = AsyncMock()
    mock_db.expunge_all = MagicMock()
    classifier = _GatedClassifier()

    step = asyncio.create_task(run_classify_step(db=mock_db, classifier=classifier, commit_batch_size=2))
    await asyncio.wait_for(classifier.two_started.wait(), timeout=5)

    # Group 1 is still classifying, and group 2 has already started.
    assert classifier.started == ["Job 1", "Job 3"]
    mock_db.commit.assert_not_called()

    classifier.release["Job 3"].set()
    classifier.release["Job 1"].set()
    result = await asyncio.wait_for(step, timeout=5)

    assert result == ClassifyStepResult(success_count=4, error_count=0, processed_count=4)
    assert mock_db.commit.call_count == 2


@pytest.mark.asyncio
async def test_a_failing_group_cancels_the_prefetched_one():
    mock_db = AsyncMock()
    total = MagicMock()
    total.scalar = MagicMock(return_value=4)
    first, second = MagicMock(), MagicMock()
    first.all = MagicMock(return_value=_rows(1, 2))
    second.all = MagicMock(return_value=_rows(3, 4))
    mock_db.execute.side_effect = [total, MagicMock(), first, second]
    mock_db.commit = AsyncMock()
    cancelled: list[str] = []

    class _Classifier:
        async def classify_batch_with_reasons(self, inputs):
            if inputs[0][0] == "Job 1":
                await asyncio.sleep(0)
                raise RuntimeError("llm down")
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.append(inputs[0][0])
                raise
            raise AssertionError("unreachable")

    with pytest.raises(RuntimeError, match="llm down"):
        await asyncio.wait_for(run_classify_step(db=mock_db, classifier=_Classifier(), commit_batch_size=2), timeout=5)

    assert cancelled == ["Job 3"]
    mock_db.commit.assert_not_called()


@pytest.mark.asyncio
async def test_a_failed_commit_cancels_the_prefetched_group():
    mock_db = AsyncMock()
    total = MagicMock()
    total.scalar = MagicMock(return_value=4)
    first, second = MagicMock(), MagicMock()
    first.all = MagicMock(return_value=_rows(1, 2))
    second.all = MagicMock(return_value=_rows(3, 4))
    mock_db.execute.side_effect = [total, MagicMock(), first, second, MagicMock()]
    mock_db.commit = AsyncMock(side_effect=RuntimeError("db gone"))
    classifier = _GatedClassifier()
    classifier.release["Job 1"] = asyncio.Event()
    classifier.release["Job 1"].set()

    with pytest.raises(RuntimeError, match="db gone"):
        await asyncio.wait_for(run_classify_step(db=mock_db, classifier=classifier, commit_batch_size=2), timeout=5)

    assert classifier.started == ["Job 1", "Job 3"]
    assert classifier.cancelled == ["Job 3"]


class _FakeLocalClassifier:
    def __init__(self, predictions):
        self.predictions = predictions
        self.seen_titles: list[str] = []

    def predict_batch(self, embeddings, titles):
        from pipeline.stages.classification.local_classifier import LocalPrediction

        self.seen_titles.extend(titles)
        return [LocalPrediction(category=cat, confidence=conf) for cat, conf in self.predictions[: len(titles)]]


@pytest.mark.asyncio
async def test_local_cascade_accepts_high_confidence_and_escalates_rest():
    rows = [
        MagicMock(id=1, title="Backend Engineer", description_text="d1", posted_at=None, description_embedding=[0.1] * 4),
        MagicMock(id=2, title="Ambiguous Ops", description_text="d2", posted_at=None, description_embedding=[0.2] * 4),
        MagicMock(id=3, title="Old Unembedded", description_text="d3", posted_at=None, description_embedding=None),
    ]
    mock_db = _db_returning(rows)
    llm_inputs_seen: list[tuple[str, str]] = []

    class _TrackingLLM:
        async def classify_batch_with_reasons(self, inputs):
            llm_inputs_seen.extend(inputs)
            return [("operations", "ok"), ("sales", "ok")]

    local = _FakeLocalClassifier([("software_engineering", 0.93), ("operations", 0.62)])

    result = await run_classify_step(
        db=mock_db,
        classifier=_TrackingLLM(),
        commit_batch_size=10,
        local_classifier=local,
        confidence_threshold=0.80,
    )

    assert result == ClassifyStepResult(success_count=3, error_count=0, processed_count=3, local_count=1)
    assert local.seen_titles == ["Backend Engineer", "Ambiguous Ops"]
    assert llm_inputs_seen == [("Ambiguous Ops", "d2"), ("Old Unembedded", "d3")]


@pytest.mark.asyncio
async def test_local_only_mode_when_llm_unavailable_does_not_penalize_escalated_rows():
    rows = [
        MagicMock(id=1, title="Registered Nurse", description_text="d1", posted_at=None, description_embedding=[0.1] * 4),
        MagicMock(id=2, title="Blurry Role", description_text="d2", posted_at=None, description_embedding=[0.2] * 4),
    ]
    mock_db = _db_returning(rows)
    local = _FakeLocalClassifier([("healthcare", 0.95), ("operations", 0.55)])

    result = await run_classify_step(
        db=mock_db,
        classifier=None,
        commit_batch_size=10,
        local_classifier=local,
        confidence_threshold=0.80,
    )

    assert result == ClassifyStepResult(success_count=1, error_count=1, processed_count=2, local_count=1)
    statements = [_sql(call.args[0]) for call in mock_db.execute.call_args_list]
    assert not any("classification_failures=(" in sql for sql in statements)


@pytest.mark.asyncio
async def test_ephemeral_embedder_routes_unembedded_jobs_through_local_classifier():
    long_desc = "Build scalable backend services, distributed systems, and Python APIs for production."
    rows = [
        MagicMock(id=1, title="Backend Engineer", description_text=long_desc, posted_at=None, description_embedding=[0.1] * 4),
        MagicMock(id=2, title="Senior Data Engineer", description_text=long_desc, posted_at=None, description_embedding=None),
        MagicMock(id=3, title="Ambiguous Generalist", description_text=long_desc, posted_at=None, description_embedding=None),
        MagicMock(id=4, title="Tiny Stub", description_text="short", posted_at=None, description_embedding=None),
    ]
    mock_db = _db_returning(rows)
    llm_inputs_seen: list[tuple[str, str]] = []
    ephemeral_texts_seen: list[str] = []

    class _FakeEphemeralEmbedder:
        async def embed_many(self, texts, batch_size=32):
            ephemeral_texts_seen.extend(texts)
            return [[0.5] * 4 for _ in texts]

    class _TrackingLLM:
        async def classify_batch_with_reasons(self, inputs):
            llm_inputs_seen.extend(inputs)
            return [("operations", "ok"), ("sales", "ok")]

    # Predictions match order: stored row 1, then ephemeral rows 2 and 3.
    local = _FakeLocalClassifier([
        ("software_engineering", 0.94),
        ("data_engineering", 0.91),
        ("operations", 0.61),
    ])

    result = await run_classify_step(
        db=mock_db,
        classifier=_TrackingLLM(),
        commit_batch_size=10,
        local_classifier=local,
        confidence_threshold=0.80,
        ephemeral_embedder=_FakeEphemeralEmbedder(),
    )

    assert result == ClassifyStepResult(
        success_count=4,
        error_count=0,
        processed_count=4,
        local_count=2,
        ephemeral_embedded_count=2,
    )
    assert len(ephemeral_texts_seen) == 2
    assert local.seen_titles == ["Backend Engineer", "Senior Data Engineer", "Ambiguous Generalist"]
    assert llm_inputs_seen == [("Ambiguous Generalist", long_desc), ("Tiny Stub", "short")]


@pytest.mark.asyncio
async def test_ephemeral_embedder_failure_falls_back_to_llm():
    long_desc = "Manage financial planning, forecasting, and quarterly budget analysis across departments."
    rows = [
        MagicMock(id=1, title="Finance Analyst", description_text=long_desc, posted_at=None, description_embedding=None),
    ]
    mock_db = _db_returning(rows)
    llm_inputs_seen: list[tuple[str, str]] = []

    class _FailingEmbedder:
        async def embed_many(self, _texts, batch_size=32):
            raise RuntimeError("embedding server 503")

    class _TrackingLLM:
        async def classify_batch_with_reasons(self, inputs):
            llm_inputs_seen.extend(inputs)
            return [("finance", "ok")]

    local = _FakeLocalClassifier([])

    result = await run_classify_step(
        db=mock_db,
        classifier=_TrackingLLM(),
        commit_batch_size=10,
        local_classifier=local,
        confidence_threshold=0.80,
        ephemeral_embedder=_FailingEmbedder(),
    )

    assert result == ClassifyStepResult(
        success_count=1,
        error_count=0,
        processed_count=1,
        local_count=0,
        ephemeral_embedded_count=0,
    )
    assert llm_inputs_seen == [("Finance Analyst", long_desc)]


def _hashed_rows():
    return [
        MagicMock(id=22, title="B", description_text="d2", posted_at=None, embedding_input_hash="hash-b"),
        MagicMock(id=11, title="A", description_text="d1", posted_at=None, embedding_input_hash=None),
    ]


@pytest.mark.asyncio
async def test_category_write_only_applies_to_the_text_version_that_was_classified():
    mock_db = _db_returning(_hashed_rows())

    await run_classify_step(
        db=mock_db,
        classifier=_FakeClassifier([("finance", "ok"), ("finance", "ok")]),
        commit_batch_size=10,
    )

    update_call = next(c for c in mock_db.execute.call_args_list if "SET job_category" in _sql(c.args[0]))
    sql = _sql(update_call.args[0])
    assert "jobs.embedding_input_hash IS NOT DISTINCT FROM v.read_hash" in sql
    # rows are written in id order so concurrent multi-row updates lock consistently
    params = list(update_call.args[0].compile().params.values())
    assert params.index(11) < params.index(22)
    assert "hash-b" in params


@pytest.mark.asyncio
async def test_failure_counter_is_guarded_by_the_text_version_too():
    mock_db = _db_returning(_hashed_rows())

    await run_classify_step(
        db=mock_db,
        classifier=_FakeClassifier([(None, "no_mappable_token"), (None, "invalid_json_shape")]),
        commit_batch_size=10,
    )

    call = next(c for c in mock_db.execute.call_args_list if "classification_failures=(" in _sql(c.args[0]))
    sql = _sql(call.args[0])
    assert "jobs.embedding_input_hash IS NOT DISTINCT FROM f.read_hash" in sql
    assert "jobs.job_category IS NULL" in sql
    params = list(call.args[0].compile().params.values())
    assert params.index(11) < params.index(22)
    assert "hash-b" in params


@pytest.mark.asyncio
async def test_stop_event_ends_the_sweep_at_the_next_batch_boundary():
    mock_db = AsyncMock()
    total = MagicMock()
    total.scalar = MagicMock(return_value=6)
    groups = [MagicMock(), MagicMock(), MagicMock()]
    groups[0].all = MagicMock(return_value=_rows(1, 2))
    groups[1].all = MagicMock(return_value=_rows(3, 4))
    groups[2].all = MagicMock(return_value=_rows(5, 6))
    mock_db.execute.side_effect = [total, MagicMock(), *groups, *[MagicMock() for _ in range(4)]]
    mock_db.commit = AsyncMock()
    mock_db.expunge_all = MagicMock()
    stop = asyncio.Event()

    class _StoppingClassifier(_FakeClassifier):
        async def classify_batch_with_reasons(self, inputs):
            stop.set()  # ingest finished while the first group was classifying
            return [("finance", "ok")] * len(inputs)

    result = await run_classify_step(
        db=mock_db, classifier=_StoppingClassifier([]), commit_batch_size=2, stop_event=stop
    )

    # The group already prefetched finishes; the third is never fetched.
    assert result.processed_count == 4
    assert mock_db.commit.call_count == 2
    fetches = [c for c in mock_db.execute.call_args_list if "FROM jobs" in _sql(c.args[0]) and "LIMIT" in _sql(c.args[0])]
    assert len(fetches) == 2


@pytest.mark.asyncio
async def test_quiet_when_empty_skips_parked_warning_and_query(caplog):
    mock_db = AsyncMock()
    total = MagicMock()
    total.scalar = MagicMock(return_value=0)
    mock_db.execute.return_value = total

    with caplog.at_level("WARNING"):
        result = await run_classify_step(
            db=mock_db,
            classifier=_FakeClassifier([]),
            commit_batch_size=10,
            quiet_when_empty=True,
        )

    assert result == ClassifyStepResult(success_count=0, error_count=0, processed_count=0)
    assert mock_db.execute.call_count == 1
    assert "Skipping" not in caplog.text


@pytest.mark.asyncio
async def test_quiet_when_empty_skips_parked_query_even_when_jobs_exist():
    mock_db = AsyncMock()
    total_res = MagicMock()
    total_res.scalar = MagicMock(return_value=1)
    batch_res = MagicMock()
    batch_res.all = MagicMock(return_value=_rows(1))
    mock_db.execute.side_effect = [total_res, batch_res, MagicMock()]
    mock_db.commit = AsyncMock()
    mock_db.rollback = AsyncMock()
    mock_db.expunge_all = MagicMock()

    result = await run_classify_step(
        db=mock_db,
        classifier=_FakeClassifier([("finance", "ok")]),
        commit_batch_size=10,
        quiet_when_empty=True,
    )

    assert result.success_count == 1
    assert all("classification_failures >=" not in _sql(c.args[0]) for c in mock_db.execute.call_args_list)


@pytest.mark.asyncio
async def test_run_classify_step_rolls_back_read_transaction_before_llm_wait():
    events: list[str] = []
    mock_db = _db_returning(_rows(1))

    async def _rollback():
        events.append("rollback")

    mock_db.rollback = AsyncMock(side_effect=_rollback)

    class _TrackingClassifier(_FakeClassifier):
        async def classify_batch_with_reasons(self, inputs):
            await asyncio.sleep(0)
            events.append("llm")
            return await super().classify_batch_with_reasons(inputs)

    await run_classify_step(
        db=mock_db,
        classifier=_TrackingClassifier([("finance", "ok")]),
        commit_batch_size=10,
    )

    assert "rollback" in events
    assert events.index("rollback") < events.index("llm")


@pytest.mark.asyncio
async def test_a_group_whose_jobs_are_all_gone_does_not_end_the_step():
    """Skipping earlier jobs lists the candidates up front; some may be classified or changed since."""
    mock_db = _db_returning([])
    ids, gone, left = MagicMock(), MagicMock(), MagicMock()
    ids.scalars = MagicMock(return_value=[9, 1, 2, 3, 4])
    gone.all = MagicMock(return_value=[])
    left.all = MagicMock(return_value=_rows(3, 4))
    mock_db.execute.side_effect = [ids, MagicMock(), gone, left, MagicMock()]

    result = await run_classify_step(
        db=mock_db, classifier=_FakeClassifier([("finance", "ok")] * 2), commit_batch_size=2, rejected_ids={9}
    )

    assert result == ClassifyStepResult(success_count=2, error_count=0, processed_count=2)


class _CountingEmbedder:
    def __init__(self, vector=None, failures=()):
        self.vector = vector
        self.failures = list(failures)
        self.requests = 0

    async def embed_many(self, texts, batch_size):
        self.requests += 1
        if self.failures:
            raise self.failures.pop(0)
        if self.vector is None:
            raise EmbeddingError("connection refused", retryable=True)
        return [self.vector] * len(texts)


class _GivesUpAtOnce:
    def __init__(self, error):
        self.error = error
        self.stop_error = None

    async def classify_batch_with_reasons(self, inputs):
        self.stop_error = self.error
        return [(None, "http_or_timeout_error")] * len(inputs)


def _db_with_groups(groups):
    mock_db = _db_returning([])
    pending = iter(groups)

    async def _execute(statement):
        sql = _sql(statement)
        result = MagicMock()
        result.scalar = MagicMock(return_value=0 if ">=" in sql else sum(map(len, groups)))
        if sql.startswith("SELECT jobs.id"):
            result.all = MagicMock(return_value=next(pending, []))
        return result

    mock_db.execute.side_effect = _execute
    return mock_db


def _embeddable(count: int, embedding=None) -> list:
    text = "A description long enough for an ephemeral embedding of this posting."
    return [
        MagicMock(id=uuid4(), title="T", description_text=text, posted_at=None, description_embedding=embedding)
        for _ in range(count)
    ]


def _local(confidence: float):
    local = MagicMock()
    local.predict_batch = lambda vectors, _titles: [MagicMock(category="finance", confidence=confidence)] * len(vectors)
    return local


@pytest.mark.asyncio
async def test_a_dead_embedding_endpoint_is_not_asked_for_every_remaining_group():
    embedder = _CountingEmbedder()

    result = await run_classify_step(
        db=_db_with_groups([*(_embeddable(2) for _ in range(10)), _embeddable(2, embedding=[1.0])]),
        classifier=None,
        commit_batch_size=2,
        local_classifier=_local(1.0),
        ephemeral_embedder=embedder,
    )

    assert embedder.requests <= MAX_CONSECUTIVE_FAILURES + 1  # one more group was already prefetched
    assert (result.processed_count, result.local_count) == (22, 2)  # stored embeddings are still used


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failures",
    [
        [EmbeddingError("503", retryable=True)] * (MAX_CONSECUTIVE_FAILURES - 1),  # a blip
        [EmbeddingError("text refused", retryable=False)] * 8,  # jobs that cannot be embedded
    ],
)
async def test_a_few_failed_embeddings_do_not_end_embedding_for_the_step(failures):
    failed = len(failures)
    embedder = _CountingEmbedder(vector=[0.0], failures=failures)

    result = await run_classify_step(
        db=_db_with_groups([_embeddable(2) for _ in range(20)]),
        classifier=None,
        commit_batch_size=2,
        local_classifier=_local(1.0),
        ephemeral_embedder=embedder,
    )

    assert embedder.requests == 20
    assert result.local_count == (20 - failed) * 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("shared", "error", "stops"),
    [
        (True, ClassificationUnavailableError("down"), True),
        (False, ClassificationUnavailableError("down"), False),
        (True, ClassificationAuthError("401"), False),  # the embedding key may be another, valid one
    ],
)
async def test_embedding_stops_with_the_llm_only_when_they_share_a_server_that_is_down(shared, error, stops):
    embedder = _CountingEmbedder(vector=[0.0])

    result = await run_classify_step(
        db=_db_with_groups([_embeddable(2) for _ in range(10)]),
        classifier=_GivesUpAtOnce(error),
        commit_batch_size=2,
        local_classifier=_local(0.0),
        ephemeral_embedder=embedder,
        embedder_shares_llm_endpoint=shared,
    )

    assert embedder.requests <= 2 if stops else embedder.requests == 10
    assert (result.processed_count, result.stop_error) == (20, error)
