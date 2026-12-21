"""Background classification during ingest plus the final classify step, against PostgreSQL.

Set PIPELINE_TEST_DATABASE_URL to a migrated disposable PostgreSQL database.
Each test runs in an outer transaction that is rolled back.
"""

from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pipeline.domain import JobSchema
from pipeline.domain.sync_result import IngestResult
from pipeline.runtime.orchestrator import PipelineRunner, steps
from pipeline.stages.classification.llm_client import ClassificationUnavailableError
from pipeline.stages.ingest.upsert import upsert_jobs

TEST_DATABASE_URL = os.getenv("PIPELINE_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not TEST_DATABASE_URL, reason="PIPELINE_TEST_DATABASE_URL is not configured"),
]

SWEEPS = 4
REJECTED = (None, "no_mappable_token")
DEFERRED = (None, "http_or_timeout_error")
CLASSIFIED = ("finance", "ok")


@pytest.fixture
async def session():
    assert TEST_DATABASE_URL is not None
    engine = create_async_engine(TEST_DATABASE_URL)
    async with engine.connect() as connection:
        transaction = await connection.begin()
        await connection.execute(text("UPDATE jobs SET job_category = 'other' WHERE job_category IS NULL"))
        factory = async_sessionmaker(bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint")
        async with factory() as db:
            yield db
        await transaction.rollback()
    await engine.dispose()


async def _add_jobs(session, *titles: str) -> None:
    jobs = [
        JobSchema(
            source="greenhouse",
            title=title,
            company="Overlap Test",
            location="Remote",
            apply_url=f"https://example.invalid/overlap/{uuid4()}",
            description_text="A description long enough for a job posting in the overlap test.",
        )
        for title in titles
    ]
    await upsert_jobs(session, jobs, sync_id=uuid4(), batch_size=100)


async def _stored(session) -> dict[str, tuple[str | None, int]]:
    rows = await session.execute(
        text("SELECT title, job_category, classification_failures FROM jobs WHERE company = 'Overlap Test'")
    )
    return {title: (category, failures) for title, category, failures in rows}


class _Llm:
    """Answers per title: ``answers[title]`` lists its outcomes, the last one repeating."""

    def __init__(self, answers: dict[str, list[tuple[str | None, str]]]) -> None:
        self.answers = answers
        self.seen: list[str] = []
        self.stop_error: Exception | None = None

    async def classify_batch_with_reasons(self, inputs):
        outcomes = []
        for title, _description in inputs:
            self.seen.append(title)
            queue = self.answers.get(title, [CLASSIFIED])
            outcomes.append(queue.pop(0) if len(queue) > 1 else queue[0])
        return outcomes


class _Embedder:
    def __init__(self) -> None:
        self.embedded = 0

    async def embed_many(self, texts, batch_size):
        self.embedded += len(texts)
        return [[0.0]] * len(texts)


class _UnsureLocalClassifier:
    def predict_batch(self, vectors, _titles):
        return [SimpleNamespace(category="finance", confidence=0.0)] * len(vectors)


@pytest.fixture
def overlap(session, monkeypatch):
    """Run ingest with ``SWEEPS`` background sweeps, using the real classify step on ``session``."""

    async def run(llm: _Llm, *, local=None, embedder=None) -> SimpleNamespace:
        waits: list[float] = []
        enough_sweeps = asyncio.Event()

        class _SessionCtx:
            async def __aenter__(self):
                return session

            async def __aexit__(self, *_exc):
                return None

        async def _ingest(**_kwargs):
            await asyncio.wait_for(enough_sweeps.wait(), timeout=20)
            return IngestResult.empty(uuid4())

        async def _wait_for(awaitable, timeout):
            awaitable.close()
            waits.append(timeout)
            if len(waits) > SWEEPS:
                enough_sweeps.set()
                await asyncio.sleep(0)
                return True
            raise TimeoutError

        async def _reachable(_url):
            return True

        async def _no_embeddings(**_kwargs):
            return 0, 3  # three jobs that fail to embed on every sweep

        async def _reset():
            llm.stop_error = None

        monkeypatch.setattr(steps, "asyncio", SimpleNamespace(**{**vars(asyncio), "wait_for": _wait_for}))
        monkeypatch.setattr(steps, "fetch_and_ingest", _ingest)
        monkeypatch.setattr(steps, "generate_embeddings", _no_embeddings)
        monkeypatch.setattr(steps, "AsyncSessionLocal", _SessionCtx)
        monkeypatch.setattr(steps.health, "ai_endpoint_reachable", _reachable)
        monkeypatch.setattr(steps, "get_classifier", lambda: llm)
        monkeypatch.setattr(steps, "get_local_classifier", lambda: local)
        monkeypatch.setattr(steps, "_create_ephemeral_embedder", lambda: embedder)
        monkeypatch.setattr(steps, "reset_classifier_async", _reset)
        runner = PipelineRunner()
        runner._overlap_ai_during_ingest = True
        await runner.step_ingest(None)
        return SimpleNamespace(runner=runner, waits=waits)

    return run


@pytest.mark.asyncio
async def test_a_rejected_job_uses_one_attempt_per_run(session, overlap) -> None:
    await _add_jobs(session, "good", "unmappable")
    llm = _Llm({"unmappable": [REJECTED]})

    run = await overlap(llm)
    await run.runner.step_classify(None)

    assert sorted(llm.seen) == ["good", "unmappable"]
    assert await _stored(session) == {"good": ("finance", 0), "unmappable": (None, 1)}
    assert run.runner._bg_classify_errors == 1

    # The next run tries it again.
    run.runner._classify_rejected_ids = set()
    await run.runner.step_classify(None)
    assert await _stored(session) == {"good": ("finance", 0), "unmappable": (None, 2)}


@pytest.mark.asyncio
async def test_a_job_deferred_in_the_overlap_is_tried_again_by_the_final_step(session, overlap) -> None:
    await _add_jobs(session, "unlucky")
    llm = _Llm({"unlucky": [DEFERRED, CLASSIFIED]})

    run = await overlap(llm)

    assert llm.seen == ["unlucky"]  # not once per sweep
    assert run.runner._bg_classify_errors == 0

    assert await run.runner.step_classify(None) == (1, 0)
    assert await _stored(session) == {"unlucky": ("finance", 0)}


@pytest.mark.asyncio
async def test_sweeps_that_classify_nothing_back_off_and_embed_nothing_twice(session, overlap) -> None:
    await _add_jobs(session, *(f"unsure {n}" for n in range(5)))
    llm = _Llm({f"unsure {n}": [DEFERRED] for n in range(5)})
    embedder = _Embedder()

    run = await overlap(llm, local=_UnsureLocalClassifier(), embedder=embedder)

    assert embedder.embedded == 5
    assert run.waits == sorted(run.waits) and run.waits[-1] == 60.0, run.waits


@pytest.mark.asyncio
async def test_new_jobs_are_still_classified_beside_unresolved_ones(session, overlap) -> None:
    """Skipping unresolved jobs reads candidates by id, over several groups and with a limit."""
    from pipeline.runtime.classify_step import run_classify_step

    await _add_jobs(session, *(f"stuck {n}" for n in range(3)))
    llm = _Llm({f"stuck {n}": [DEFERRED] for n in range(3)})
    rejected: set = set()
    deferred: set = set()

    async def classify(limit=None):
        return await run_classify_step(
            db=session, classifier=llm, commit_batch_size=2, limit=limit, rejected_ids=rejected, deferred_ids=deferred
        )

    await classify()
    assert (len(rejected), len(deferred)) == (0, 3)

    await _add_jobs(session, *(f"new {n}" for n in range(7)))
    llm.seen.clear()
    assert (await classify(limit=3)).success_count == 3
    assert (await classify()).success_count == 4
    assert sorted(llm.seen) == [f"new {n}" for n in range(7)]
    assert (await classify()).processed_count == 0


class _DyingLlm(_Llm):
    """Classifies the first group, then the endpoint goes away."""

    async def classify_batch_with_reasons(self, inputs):
        if self.stop_error is None and not self.seen:
            return await super().classify_batch_with_reasons(inputs)
        self.seen.extend(title for title, _ in inputs)
        self.stop_error = ClassificationUnavailableError("endpoint down")
        return [DEFERRED] * len(inputs)


@pytest.mark.asyncio
async def test_an_outage_ends_the_classify_step_without_completing_it(session, monkeypatch, overlap) -> None:
    await _add_jobs(session, *(f"job {n:02}" for n in range(20)))
    llm = _DyingLlm({})
    run = await overlap(_Llm({f"job {n:02}": [DEFERRED] for n in range(20)}))  # nothing classified by the overlap
    monkeypatch.setattr(steps, "get_classifier", lambda: llm)
    run.runner.classify_commit_batch_size = 2
    completed: list[str] = []

    async def _mark_step_complete(step, _results=None):
        completed.append(step)

    with pytest.raises(ClassificationUnavailableError):
        await run.runner.step_classify(SimpleNamespace(mark_step_complete=_mark_step_complete))

    assert completed == []
    assert len(llm.seen) <= 6  # of 20: the group that hit the outage, and the one already prefetched
    stored = await _stored(session)
    assert sum(category == "finance" for category, _ in stored.values()) == 2  # the finished group is kept
    assert {failures for _, failures in stored.values()} == {0}


@pytest.mark.asyncio
async def test_an_outage_in_the_overlap_neither_fails_ingest_nor_is_retried_until_the_final_step(
    session, monkeypatch, overlap
) -> None:
    await _add_jobs(session, *(f"job {n:02}" for n in range(4)))
    llm = _DyingLlm({})
    llm.seen.append("")  # already past the first group: down from the start

    run = await overlap(llm)

    assert len(llm.seen) == 1 + 4  # one sweep, not one per sweep
    assert run.runner._bg_classify_errors == 0
    assert llm.stop_error is None  # the stopped client was dropped

    monkeypatch.setattr(steps, "get_classifier", lambda: _Llm({}))
    assert await run.runner.step_classify(None) == (4, 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("answers_local", [True, False])
async def test_the_local_classifier_finishes_the_backlog_after_an_outage(session, monkeypatch, overlap, answers_local) -> None:
    await _add_jobs(session, *(f"job {n:02}" for n in range(20)))
    down = _Llm({f"job {n:02}": [DEFERRED] for n in range(20)})
    run = await overlap(down, local=_UnsureLocalClassifier(), embedder=_Embedder())

    class _Local:
        def predict_batch(self, vectors, titles):
            confident = 1.0 if answers_local else 0.0
            # The newest jobs are the hard ones: the LLM is asked, and found down, right away.
            return [SimpleNamespace(category="finance", confidence=0.0 if i == 0 else confident) for i in range(len(titles))]

    llm = _DyingLlm({})
    llm.seen.append("")
    monkeypatch.setattr(steps, "get_classifier", lambda: llm)
    monkeypatch.setattr(steps, "get_local_classifier", _Local)
    # Embeddings come from another server, which is still up.
    monkeypatch.setattr(steps, "_ai_base_url", lambda step: f"http://{step}.invalid")
    run.runner.classify_commit_batch_size = 2

    with pytest.raises(ClassificationUnavailableError):
        await run.runner.step_classify(None)

    stored = await _stored(session)
    assert sum(category == "finance" for category, _ in stored.values()) == (10 if answers_local else 0)
    assert {failures for _, failures in stored.values()} == {0}
    assert len(llm.seen) <= 1 + 4  # the LLM is not asked again once it is given up on


@pytest.mark.asyncio
async def test_the_overlap_goes_on_locally_after_the_llm_stops(session, overlap) -> None:
    await _add_jobs(session, "hard", "easy")

    class _Local:
        def predict_batch(self, vectors, titles):
            return [SimpleNamespace(category="finance", confidence=float(title == "easy")) for title in titles]

    llm = _DyingLlm({})
    llm.seen.append("")

    run = await overlap(llm, local=_Local(), embedder=_Embedder())

    assert llm.seen == ["", "hard"]
    assert await _stored(session) == {"easy": ("finance", 0), "hard": (None, 0)}
    assert run.runner._bg_classify_local == 1
