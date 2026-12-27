from __future__ import annotations

from pipeline.tests.paths import PROJECT_ROOT
import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.sql import visitors
from sqlalchemy.sql.selectable import Values

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.cli import run_pipeline
from pipeline.domain.sync_result import SYNC_SOURCES, IngestResult
from pipeline.infra.models import PipelineRunStatus
from pipeline.infra.pipeline_config import Config
from pipeline.runtime.orchestrator import PipelineRunner, SyncSafetyAssessment
from pipeline.runtime.step_order import PIPELINE_STEPS


@pytest.fixture(autouse=True)
def _no_orphan_sweep(monkeypatch):
    """Runner tests stub the sweep; it is covered by its own tests."""
    from pipeline.repositories.orphan_sweep import SweepResult
    from pipeline.runtime.orchestrator import PipelineRunner as _Runner

    async def _sweep(self, _state):
        return SweepResult(skipped_reason="stubbed")

    monkeypatch.setattr(_Runner, "sweep_orphans", _sweep)


@pytest.fixture(autouse=True)
def _ai_endpoint_reachable(monkeypatch):
    """Keep step tests off the network: the AI endpoint probe answers 'up'."""

    async def _reachable(_base_url: str, timeout: float = 5.0) -> bool:
        return True

    monkeypatch.setattr("pipeline.runtime.health.ai_endpoint_reachable", _reachable)


def make_fake_state(*, default_run_id="run-1", on_init=None, on_step_complete=None, resume_walker=False):
    """Build a stand-in for PipelineStateManager.

    The runner only ever calls the async context-manager protocol plus
    start_run / mark_step_complete / mark_completed / mark_failed, so those are
    all this implements. The hooks cover the only things individual tests care
    about: what run_id the runner constructed it with, and which steps it
    marked complete.
    """

    class _FakeState:
        def __init__(self, run_id=None):
            if on_init is not None:
                on_init(run_id)
            self.run_id = run_id or default_run_id
            self.failed_step = None

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def start_run(self):
            return self.run_id

        async def mark_completed(self, _results=None):
            return None

        async def mark_failed(self, _error, step):
            self.failed_step = step

        async def mark_step_complete(self, step, _results=None):
            if on_step_complete is not None:
                on_step_complete(step)

        def get_resume_step(self, run):
            if not resume_walker:
                return None
            steps = PIPELINE_STEPS
            if not run.step_completed:
                return steps[0]
            idx = steps.index(run.step_completed)
            return steps[idx + 1] if idx < len(steps) - 1 else None

    return _FakeState


def _ingest_result(total: int = 0, *, complete: bool = True) -> IngestResult:
    return IngestResult(
        sync_id=uuid4(),
        total_fetched=total,
        source_counts={"greenhouse": total, "lever": 0, "ashby": 0},
        fetch_error_counts={"greenhouse": 0, "lever": 0, "ashby": 0},
        source_complete=dict.fromkeys(SYNC_SOURCES, complete),
    )


@asynccontextmanager
async def _no_sync_lock():
    yield


async def _unsafe_assessment(*_args, **_kwargs) -> SyncSafetyAssessment:
    return SyncSafetyAssessment(
        safe=False,
        reasons=("test unsafe sync",),
        stale_count=33_971,
        source_counts={"greenhouse": 582, "lever": 0, "ashby": 0},
        previous_source_counts=None,
    )


class _FakeSort:
    def __init__(self, name: str):
        self.name = name

    def nulls_last(self):
        return self


class _FakeEqPredicate:
    def __init__(self, column, value):
        self.column = column
        self.value = value


class _FakeLessPredicate:
    def __init__(self, value):
        self.value = value


class _FakeColumn:
    def __init__(self, name: str):
        self.name = name

    def __eq__(self, other):
        return _FakeEqPredicate(self.name, other)

    def is_(self, _value):
        return self

    def __le__(self, _other):
        return self

    def __lt__(self, other):
        return _FakeLessPredicate(other)

    def desc(self):
        return _FakeSort(self.name)

    def asc(self):
        return _FakeSort(self.name)

    def notin_(self, values):
        return _FakeNotInPredicate(values)


class _FakeNotInPredicate:
    def __init__(self, values):
        self.values = set(values)


class _FakeJobModel:
    job_category = _FakeColumn("job_category")
    classification_next_retry_at = _FakeColumn("classification_next_retry_at")
    classification_attempts = _FakeColumn("classification_attempts")
    posted_at = _FakeColumn("posted_at")
    id = _FakeColumn("id")
    title = _FakeColumn("title")
    description_text = _FakeColumn("description_text")


class _FakeQuery:
    def __init__(self, kind: str):
        self.kind = kind
        self.limit_value: int | None = None
        self.excluded_ids: set | None = None
        self.before_id = None

    def select_from(self, _obj):
        return self

    def where(self, *_args):
        def visit(arg):
            # Handle real SQLAlchemy BinaryExpression objects (e.g., Job.id.notin_(...))
            if isinstance(arg, _FakeLessPredicate):
                self.before_id = arg.value
            elif hasattr(arg, "left") and hasattr(arg.left, "name") and arg.left.name == "id":
                if hasattr(arg, "right") and hasattr(arg.right, "value"):
                    value = arg.right.value
                    if isinstance(value, (set, list, tuple)):
                        self.excluded_ids = set(value)
                    else:
                        self.before_id = value
            # Handle fake _FakeNotInPredicate objects (for backward compatibility)
            elif isinstance(arg, _FakeNotInPredicate):
                self.excluded_ids = set(arg.values)
            get_children = getattr(arg, "get_children", None)
            if callable(get_children):
                for child in get_children():
                    visit(child)

        for arg in _args:
            visit(arg)
        return self

    def order_by(self, *_args):
        return self

    def limit(self, value: int):
        self.limit_value = value
        return self


class _FakeResult:
    def __init__(self, scalar_value=None, items=None):
        self._scalar_value = scalar_value
        self._items = items or []

    def scalar(self):
        return self._scalar_value

    def scalars(self):
        return self

    def all(self):
        return list(self._items)


class _FakeUpdate:
    def __init__(self, model):
        self.model = model
        self.update_values = {}
        self.job_id = None

    def where(self, *_args):
        for arg in _args:
            # Handle real SQLAlchemy BinaryExpression objects
            if hasattr(arg, "left") and hasattr(arg.left, "name") and arg.left.name == "id":
                if hasattr(arg, "right"):
                    self.job_id = arg.right.value if hasattr(arg.right, "value") else arg.right
            # Handle fake _FakeEqPredicate objects (for backward compatibility)
            elif isinstance(arg, _FakeEqPredicate) and arg.column == "id":
                self.job_id = arg.value
        return self

    def values(self, **kwargs):
        self.update_values.update(kwargs)
        return self


def _batched_update_rows(query):
    """Return the literal rows of an `UPDATE ... FROM (VALUES ...)`, else None.

    The VALUES construct is not reachable by iterating the statement directly;
    it is the parent table of the columns referenced in the WHERE clause.
    """
    for criterion in getattr(query, "_where_criteria", []):
        for element in visitors.iterate(criterion):
            table = getattr(element, "table", None)
            if isinstance(table, Values):
                # `_data` holds one entry per .data() call, each a list of rows.
                return [row for chunk in table._data for row in chunk]
    return None


class _FakeSession:
    def __init__(self, jobs):
        self.jobs = jobs
        self.commit_calls = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, _exc_type, _exc, _tb):
        return None

    async def execute(self, query):
        if isinstance(query, _FakeUpdate):
            for job in self.jobs:
                if getattr(job, "id", None) == query.job_id:
                    for key, value in query.update_values.items():
                        setattr(job, key, value)
                    break
            return _FakeResult()

        if type(query).__name__ == "Update":
            # Classification now issues one multi-row
            # `UPDATE ... FROM (VALUES ...)` per batch, so the job ids live in
            # the VALUES construct rather than the WHERE clause.
            batch_rows = _batched_update_rows(query)
            if batch_rows is not None:
                # (id, category, read_hash) for assignments; (id, read_hash) rows
                # are the failure counter, which these fakes do not model.
                by_id = {row[0]: row[1:] for row in batch_rows if len(row) == 3}
                for job in self.jobs:
                    category, read_hash = by_id.get(getattr(job, "id", None), (None, None))
                    # Mirrors the IS DISTINCT FROM and text-version guards of the real statement.
                    if (
                        category is not None
                        and job.job_category != category
                        and job.embedding_input_hash == read_hash
                    ):
                        job.job_category = category
                return _FakeResult()

            # Handle real single-row SQLAlchemy Update objects
            job_id = None
            update_values = {}
            for criterion in getattr(query, "_where_criteria", []):
                if hasattr(criterion, "left") and hasattr(criterion.left, "name") and criterion.left.name == "id":
                    job_id = getattr(criterion, "right", None)
            if hasattr(query, "values") and query._values:
                update_values = dict(query._values)
            if job_id is not None:
                for job in self.jobs:
                    if getattr(job, "id", None) == job_id:
                        for key, value in update_values.items():
                            setattr(job, key, value)
                        break
            return _FakeResult()

        if hasattr(query, "kind"):
            if query.kind == "count":
                remaining = sum(1 for job in self.jobs if job.job_category is None)
                return _FakeResult(scalar_value=remaining)

            remaining_jobs = sorted(
                (job for job in self.jobs if job.job_category is None),
                key=lambda job: job.id,
                reverse=True,
            )
            if query.excluded_ids:
                remaining_jobs = [job for job in remaining_jobs if getattr(job, "id", None) not in query.excluded_ids]
            if query.before_id is not None:
                remaining_jobs = [job for job in remaining_jobs if getattr(job, "id", None) < query.before_id]
            take = query.limit_value if query.limit_value is not None else len(remaining_jobs)
            return _FakeResult(items=remaining_jobs[:take])

        if hasattr(query, "__class__") and "Select" in query.__class__.__name__:
            for item in query._raw_columns:
                if hasattr(item, "__class__") and "Count" in item.__class__.__name__:
                    remaining = sum(1 for job in self.jobs if job.job_category is None)
                    return _FakeResult(scalar_value=remaining)

            remaining_jobs = [job for job in self.jobs if job.job_category is None]
            if hasattr(query, "where"):
                if (
                    hasattr(query.where, "left")
                    and hasattr(query.where.left, "column")
                    and query.where.left.column.name == "id"
                ):
                    if hasattr(query.where, "right"):
                        excluded_ids = set(query.where.right.value)
                        remaining_jobs = [job for job in remaining_jobs if getattr(job, "id", None) not in excluded_ids]

            take = len(remaining_jobs)
            if hasattr(query, "_limit") and query._limit is not None:
                take = int(query._limit)
            return _FakeResult(items=remaining_jobs[:take])

        return _FakeResult()

    async def commit(self):
        self.commit_calls += 1

    def expunge_all(self):
        pass


@pytest.mark.asyncio
async def test_step_classify_requeries_batches_after_each_commit(monkeypatch):
    jobs = [
        SimpleNamespace(id=1, title="A", description_text="d1", job_category=None, classification_attempts=0, embedding_input_hash=None),
        SimpleNamespace(id=2, title="B", description_text="d2", job_category=None, classification_attempts=0, embedding_input_hash=None),
        SimpleNamespace(id=3, title="C", description_text="d3", job_category=None, classification_attempts=0, embedding_input_hash=None),
        SimpleNamespace(id=4, title="D", description_text="d4", job_category=None, classification_attempts=0, embedding_input_hash=None),
        SimpleNamespace(id=5, title="E", description_text="d5", job_category=None, classification_attempts=0, embedding_input_hash=None),
    ]
    fake_session = _FakeSession(jobs)

    class _FakeClassifier:
        async def classify_batch(self, inputs):
            categories: list[str | None] = ["software_engineering"] * len(inputs)
            if inputs and inputs[0][0] == "E":
                categories[0] = None
            return categories

        async def classify_batch_with_reasons(self, inputs):
            categories = await self.classify_batch(inputs)
            return [(category, "ok" if category else "no_mappable_token") for category in categories]

        async def close(self):
            pass

    def fake_select(*targets):
        return _FakeQuery("count" if targets and targets[0] is _FAKE_COUNT else "jobs")

    _FAKE_COUNT = object()
    monkeypatch.setattr(
        "pipeline.infra.db.AsyncSessionLocal",
        lambda: fake_session,
    )
    monkeypatch.setattr("pipeline.infra.models.Job", _FakeJobModel)
    monkeypatch.setattr("sqlalchemy.select", fake_select)
    monkeypatch.setattr("sqlalchemy.func", SimpleNamespace(count=lambda: _FAKE_COUNT))
    monkeypatch.setattr("sqlalchemy.or_", lambda *args: args[0] if args else None)
    # `sqlalchemy.update` is deliberately left unpatched: classification builds a
    # real multi-row `UPDATE ... FROM (VALUES ...)`, which _FakeSession.execute
    # interprets via _batched_update_rows.

    def _get_classifier():
        return _FakeClassifier()

    monkeypatch.setattr("pipeline.stages.classification.get_classifier", _get_classifier)

    async def _noop_async():
        pass

    monkeypatch.setattr("pipeline.stages.classification.reset_classifier_async", _noop_async)
    import pipeline.runtime.orchestrator.steps as runner_module
    import pipeline.runtime.classify_step as classify_step_module

    monkeypatch.setattr(runner_module, "AsyncSessionLocal", lambda: fake_session)
    monkeypatch.setattr(runner_module, "get_classifier", _get_classifier)
    monkeypatch.setattr(runner_module, "reset_classifier_async", _noop_async)
    monkeypatch.setattr(classify_step_module, "select", fake_select)
    monkeypatch.setattr(classify_step_module, "func", SimpleNamespace(count=lambda: _FAKE_COUNT))

    runner = PipelineRunner(classify_commit_batch_size=2)
    success, errors = await runner.step_classify(state=None)

    assert success == 4
    assert errors == 1
    assert fake_session.commit_calls == 3


@pytest.mark.asyncio
async def test_step_classify_does_not_starve_new_rows_when_first_row_fails(monkeypatch):
    jobs = [
        SimpleNamespace(id=1, title="Failing", description_text="d1", job_category=None, embedding_input_hash=None),
        SimpleNamespace(id=2, title="Second", description_text="d2", job_category=None, embedding_input_hash=None),
    ]
    fake_session = _FakeSession(jobs)

    class _FakeClassifier:
        async def classify_batch_with_reasons(self, inputs):
            results = []
            for title, _description in inputs:
                if title == "Failing":
                    results.append((None, "no_mappable_token"))
                else:
                    results.append(("software_engineering", "ok"))
            return results

        async def close(self):
            pass

    def fake_select(*targets):
        return _FakeQuery("count" if targets[0] is _FAKE_COUNT else "jobs")

    _FAKE_COUNT = object()
    monkeypatch.setattr(
        "pipeline.infra.db.AsyncSessionLocal",
        lambda: fake_session,
    )
    monkeypatch.setattr("pipeline.infra.models.Job", _FakeJobModel)
    monkeypatch.setattr("sqlalchemy.select", fake_select)
    monkeypatch.setattr("sqlalchemy.func", SimpleNamespace(count=lambda: _FAKE_COUNT))

    monkeypatch.setattr("pipeline.stages.classification.get_classifier", lambda: _FakeClassifier())

    async def _noop_async():
        pass

    monkeypatch.setattr("pipeline.stages.classification.reset_classifier_async", _noop_async)
    import pipeline.runtime.orchestrator.steps as runner_module
    import pipeline.runtime.classify_step as classify_step_module

    monkeypatch.setattr(runner_module, "AsyncSessionLocal", lambda: fake_session)
    monkeypatch.setattr(runner_module, "get_classifier", lambda: _FakeClassifier())
    monkeypatch.setattr(runner_module, "reset_classifier_async", _noop_async)
    monkeypatch.setattr(classify_step_module, "select", fake_select)
    monkeypatch.setattr(classify_step_module, "func", SimpleNamespace(count=lambda: _FAKE_COUNT))

    runner = PipelineRunner(classify_commit_batch_size=1)
    success, errors = await runner.step_classify(state=None)

    assert success == 1
    assert errors == 1
    assert jobs[1].job_category == "software_engineering"


@pytest.mark.asyncio
async def test_run_marks_failed_with_current_step(monkeypatch):
    _FakeState = make_fake_state()

    fake_state = _FakeState()

    async def _no_incomplete_run():
        return None

    async def _ok(*_args, **_kwargs):
        return 0

    async def _ingest(*_args, **_kwargs):
        return _ingest_result()

    async def _finalize(*_args, **_kwargs):
        return 0

    async def _classify_fail(*_args, **_kwargs):
        raise RuntimeError("boom")

    runner = PipelineRunner(
        state_manager_class=lambda run_id=None: fake_state,
        get_incomplete_run_func=_no_incomplete_run,
        sync_lock_factory=_no_sync_lock,
    )
    async def _ok_pair(*_args, **_kwargs):
        return 0, 0

    runner.step_discover = _ok
    runner.step_ingest = _ingest
    runner.finalize_sync = _finalize
    runner.step_mark_stale_jobs = _ok
    runner.step_cleanup = _ok
    runner.step_classify = _classify_fail
    runner.step_embed = _ok_pair

    with pytest.raises(RuntimeError, match="boom"):
        await runner.run()

    assert fake_state.failed_step == "classify"


@pytest.mark.asyncio
async def test_run_auto_resumes_from_incomplete_db_run(monkeypatch):
    executed_steps = []
    run_id_args = []

    _FakeState = make_fake_state(default_run_id="new-run", on_init=run_id_args.append, resume_walker=True)

    async def _get_incomplete_run():
        return SimpleNamespace(id="run-123", step_completed="cleanup", started_at="now")

    async def _step(name, returns=None):
        executed_steps.append(name)
        return returns if returns is not None else 0

    async def _ingest(*_args, **_kwargs):
        executed_steps.append("ingest")
        return _ingest_result()

    runner = PipelineRunner(
        state_manager_class=_FakeState,
        get_incomplete_run_func=_get_incomplete_run,
    )
    runner.step_discover = lambda *_a, **_k: _step("discover")
    runner.step_ingest = _ingest
    runner.step_cleanup = lambda *_a, **_k: _step("cleanup")
    runner.step_classify = lambda *_a, **_k: _step("classify", (0, 0))
    runner.step_embed = lambda *_a, **_k: _step("embed", (0, 0))

    await runner.run()

    assert executed_steps == ["embed", "classify"]
    assert run_id_args == ["run-123"]


@pytest.mark.asyncio
async def test_run_resumes_post_ingest_with_persisted_sync_context(monkeypatch):
    sync_id = uuid4()
    persisted = IngestResult(
        sync_id=sync_id,
        total_fetched=270_000,
        source_counts={**dict.fromkeys(SYNC_SOURCES, 0), "greenhouse": 90_000, "lever": 90_000, "ashby": 90_000},
        fetch_error_counts=dict.fromkeys(SYNC_SOURCES, 0),
        source_complete=dict.fromkeys(SYNC_SOURCES, True),
        jobs_changed=123,
    )
    finalized = []

    def _expect_sync_id(run_id):
        assert run_id == sync_id

    _FakeState = make_fake_state(on_init=_expect_sync_id)

    async def _get_incomplete_run():
        raise AssertionError("explicit resume must look up the requested failed run")

    async def _get_resumable_run(requested_run_id):
        assert requested_run_id == sync_id
        return SimpleNamespace(
            id=sync_id,
            step_completed="ingest",
            results=json.dumps(persisted.to_metadata()),
        )

    @asynccontextmanager
    async def _no_lock():
        yield

    async def _unexpected_ingest(*_args, **_kwargs):
        raise AssertionError("resume after ingest must not fetch jobs again")

    async def _finalize(_state, ingest):
        finalized.append(ingest)
        return 5

    async def _zero(*_args, **_kwargs):
        return 0

    async def _zero_pair(*_args, **_kwargs):
        return 0, 0

    monkeypatch.setattr("pipeline.runtime.orchestrator.runner.job_sync_lock", _no_lock)
    runner = PipelineRunner(
        resume_run_id=sync_id,
        state_manager_class=_FakeState,
        get_incomplete_run_func=_get_incomplete_run,
        get_resumable_run_func=_get_resumable_run,
    )
    runner.step_ingest = _unexpected_ingest
    runner.finalize_sync = _finalize
    runner.step_cleanup = _zero
    runner.step_classify = _zero_pair
    runner.step_embed = _zero_pair

    results = await runner.run()

    assert finalized == [persisted]
    assert results["sync_id"] == str(sync_id)
    assert results["jobs_fetched"] == 270_000
    assert results["jobs_marked_inactive"] == 5


@pytest.mark.asyncio
async def test_run_resume_step_does_not_persist_across_runs(monkeypatch):
    run_id_args = []
    executed_runs = []
    current_steps = []

    _FakeState = make_fake_state(default_run_id="new-run", on_init=run_id_args.append, resume_walker=True)

    incomplete_runs = [
        SimpleNamespace(id="run-123", step_completed="cleanup", started_at="now"),
        None,
    ]

    async def _get_incomplete_run():
        return incomplete_runs.pop(0)

    def _record(name):
        async def _inner(*_args, **_kwargs):
            current_steps.append(name)
            if name == "ingest":
                return _ingest_result()
            if name in {"classify", "embed"}:
                return 0, 0
            return 0

        return _inner

    runner = PipelineRunner(
        state_manager_class=_FakeState,
        get_incomplete_run_func=_get_incomplete_run,
        sync_lock_factory=_no_sync_lock,
    )
    runner.step_discover = _record("discover")
    runner.step_ingest = _record("ingest")
    runner.step_mark_stale_jobs = _record("mark_stale_jobs")
    runner.step_cleanup = _record("cleanup")
    runner.step_classify = _record("classify")
    runner.step_embed = _record("embed")

    async def _finalize(*_args, **_kwargs):
        current_steps.extend(["mark_stale_jobs", "delete_inactive"])
        return 0

    runner.finalize_sync = _finalize

    await runner.run()
    executed_runs.append(list(current_steps))
    current_steps.clear()

    await runner.run()
    executed_runs.append(list(current_steps))

    assert executed_runs[0] == ["embed", "classify"]
    assert executed_runs[1] == [
        "ingest",
        "mark_stale_jobs",
        "delete_inactive",
        "cleanup",
        "embed",
        "classify",
    ]
    assert run_id_args == ["run-123", None]


@pytest.mark.asyncio
async def test_run_rejects_suspicious_ingest_before_any_stale_mutation(monkeypatch):
    completed_steps = []
    called_mark_stale = False

    _FakeState = make_fake_state(on_step_complete=completed_steps.append)

    async def _get_incomplete_run():
        return None

    async def _discover(*_args, **_kwargs):
        return 0

    async def _mark_stale(*_args, **_kwargs):
        nonlocal called_mark_stale
        called_mark_stale = True
        return 33971

    async def _ingest(*_args, **_kwargs):
        return _ingest_result(582)

    async def _zero(*_args, **_kwargs):
        return 0

    async def _zero_pair(*_args, **_kwargs):
        return 0, 0

    runner = PipelineRunner(
        state_manager_class=_FakeState,
        get_incomplete_run_func=_get_incomplete_run,
        sync_lock_factory=_no_sync_lock,
    )
    runner.step_discover = _discover
    runner.step_ingest = _ingest
    runner.step_mark_stale_jobs = _mark_stale
    runner.assess_sync = _unsafe_assessment
    runner.cleanup_sync_sightings = _zero
    runner.step_cleanup = _zero
    runner.step_classify = _zero_pair
    runner.step_embed = _zero_pair

    results = await runner.run()

    assert called_mark_stale is False
    assert "delete_inactive" in completed_steps


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status",
    [PipelineRunStatus.running, PipelineRunStatus.failed],
)
async def test_run_resumes_legacy_sync_inactive_at_ingest(
    status: PipelineRunStatus,
    monkeypatch: pytest.MonkeyPatch,
):
    legacy_run_id = uuid4()
    executed_steps: list[str] = []

    def _expect_legacy_run_id(run_id):
        assert run_id == legacy_run_id

    _FakeState = make_fake_state(on_init=_expect_legacy_run_id)

    async def _get_incomplete_run():
        raise AssertionError("explicit resume must use get_resumable_run")

    async def _get_resumable_run(requested_run_id):
        assert requested_run_id == legacy_run_id
        return SimpleNamespace(
            id=legacy_run_id,
            status=status,
            step_completed="sync_inactive",
            started_at="now",
        )

    async def _unexpected_discover(*_args, **_kwargs):
        raise AssertionError("legacy sync_inactive resume must not restart discovery")

    @asynccontextmanager
    async def _no_lock():
        executed_steps.append("lock_enter")
        yield
        executed_steps.append("lock_exit")

    async def _ingest(*_args, **_kwargs):
        executed_steps.append("ingest")
        return _ingest_result(30_000)

    async def _finalize(*_args, **_kwargs):
        executed_steps.append("finalize_sync")
        return 1

    def _record(name: str, result):
        async def _inner(*_args, **_kwargs):
            executed_steps.append(name)
            return result

        return _inner

    runner = PipelineRunner(
        resume_run_id=legacy_run_id,
        state_manager_class=_FakeState,
        get_incomplete_run_func=_get_incomplete_run,
        get_resumable_run_func=_get_resumable_run,
        sync_lock_factory=_no_lock,
    )
    monkeypatch.setattr("pipeline.runtime.orchestrator.runner.job_sync_lock", _no_lock)
    runner.step_discover = _unexpected_discover
    runner.step_ingest = _ingest
    runner.finalize_sync = _finalize
    runner.step_cleanup = _record("cleanup", 0)
    runner.step_classify = _record("classify", (0, 0))
    runner.step_embed = _record("embed", (0, 0))

    results = await runner.run()

    assert executed_steps == [
        "lock_enter",
        "ingest",
        "finalize_sync",
        "lock_exit",
        "cleanup",
        "embed",
        "classify",
    ]
    assert results["jobs_fetched"] == 30_000


@pytest.mark.asyncio
async def test_cli_runner_uses_dependency_injection_without_monkeypatch():
    """The CLI runner must use constructor-injected dependencies, not mutate runner globals."""
    import pipeline.runtime.orchestrator.runner as runner_module

    original_state_manager = runner_module.PipelineStateManager
    original_get_incomplete_run = runner_module.get_incomplete_run

    state_calls = []

    _FakeState = make_fake_state(default_run_id="fake-run", on_init=state_calls.append)

    async def _get_incomplete_run():
        return None

    async def _zero(*_args, **_kwargs):
        return 0

    async def _zero_pair(*_args, **_kwargs):
        return 0, 0

    async def _ingest(*_args, **_kwargs):
        return _ingest_result()

    async def _finalize(*_args, **_kwargs):
        return 0

    runner = PipelineRunner(
        state_manager_class=_FakeState,
        get_incomplete_run_func=_get_incomplete_run,
        sync_lock_factory=_no_sync_lock,
    )
    runner.step_discover = _zero
    runner.step_ingest = _ingest
    runner.finalize_sync = _finalize
    runner.step_mark_stale_jobs = _zero
    runner.step_cleanup = _zero
    runner.step_classify = _zero_pair
    runner.step_embed = _zero_pair

    await runner.run()

    assert state_calls == [None]
    assert runner_module.PipelineStateManager is original_state_manager
    assert runner_module.get_incomplete_run is original_get_incomplete_run


def test_runner_uses_configured_classify_default_and_preserves_override(monkeypatch):
    import pipeline.runtime.orchestrator.runner as runner_module

    config = Config(classify={"commit_batch_size": 50})
    monkeypatch.setattr(runner_module, "get_config", lambda: config)

    assert PipelineRunner().classify_commit_batch_size == 50
    assert PipelineRunner(classify_commit_batch_size=7).classify_commit_batch_size == 7


@pytest.mark.asyncio
async def test_runner_threads_sync_batch_and_retry_config(monkeypatch):
    import pipeline.runtime.orchestrator.steps as runner_module

    config = Config(
        sync={"sync_batch_size": 100},
        retry={
            "db_max_attempts": 5,
            "db_base_delay_seconds": 0.25,
            "db_max_delay_seconds": 2.0,
        },
    )
    runner = PipelineRunner()
    runner.config = config
    expected_sync_id = uuid4()
    calls: dict[str, dict] = {}

    class _SessionContext:
        async def __aenter__(self):
            return self

        async def __aexit__(self, _exc_type, _exc, _tb):
            return None

    async def _mark_stale(_session, received_sync_id, **kwargs):
        assert received_sync_id == expected_sync_id
        calls["mark"] = kwargs
        return 11

    monkeypatch.setattr(runner_module, "AsyncSessionLocal", _SessionContext)
    monkeypatch.setattr(runner_module, "mark_stale_jobs_inactive", _mark_stale)

    assert await runner.step_mark_stale_jobs(None, expected_sync_id) == 11
    expected = {
        "batch_size": 100,
        "max_attempts": 5,
        "base_delay": 0.25,
        "max_delay": 2.0,
    }
    assert calls == {"mark": expected}


async def test_run_sweeps_orphans_after_finalizing_the_sync(monkeypatch):
    order: list[str] = []

    class _State:
        def __init__(self, run_id=None):
            self.run_id = run_id

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return None

        async def start_run(self):
            return None

        async def mark_step_complete(self, *_a, **_k):
            return None

        async def mark_completed(self, _results):
            return None

        async def mark_failed(self, *_a):
            order.append("failed")

    async def _none(*_a, **_k):
        return None

    @asynccontextmanager
    async def _lock():
        order.append("lock")
        yield
        order.append("unlock")

    runner = PipelineRunner(
        state_manager_class=_State,
        get_incomplete_run_func=_none,
        get_resumable_run_func=_none,
        sync_lock_factory=_lock,
    )

    async def _ingest(_state):
        return IngestResult.empty(uuid4())

    async def _finalize(_state, _ingest):
        order.append("finalize")
        return 0

    async def _sweep(_state):
        order.append("sweep")

    async def _zero(*_a, **_k):
        return 0, 0

    async def _cleanup(*_a, **_k):
        return 0

    runner.step_ingest = _ingest
    runner.finalize_sync = _finalize
    runner.sweep_orphans = _sweep
    runner.step_cleanup = _cleanup
    runner.step_classify = _zero
    runner.step_embed = _zero

    await runner.run()

    # The sweep mutates job liveness, so it must run inside the sync lock.
    assert order == ["lock", "finalize", "sweep", "unlock"]


class _RecordingState:
    def __init__(self):
        self.completed: list[tuple[str, dict | None]] = []

    async def mark_step_complete(self, step, results=None):
        self.completed.append((step, results))


def _unreachable(monkeypatch, probed: list[str]):
    async def _probe(base_url: str, timeout: float = 5.0) -> bool:
        probed.append(base_url)
        return False

    monkeypatch.setattr("pipeline.runtime.health.ai_endpoint_reachable", _probe)


@pytest.mark.parametrize("step_name", ["classify", "embed"])
async def test_ai_step_is_skipped_not_failed_when_endpoint_unreachable(monkeypatch, step_name):
    import pipeline.runtime.orchestrator.steps as steps_module

    probed: list[str] = []
    _unreachable(monkeypatch, probed)
    monkeypatch.setattr(
        steps_module,
        "get_settings",
        lambda: SimpleNamespace(openai_base_url="http://embed/v1", openai_classification_url="http://classify/v1"),
    )

    def _must_not_run(*_a, **_k):
        raise AssertionError(f"{step_name} must not touch the AI service or the DB when skipped")

    monkeypatch.setattr(steps_module, "get_classifier", _must_not_run)
    monkeypatch.setattr(steps_module, "generate_embeddings", _must_not_run)
    monkeypatch.setattr(steps_module, "AsyncSessionLocal", _must_not_run)

    runner = PipelineRunner()
    state = _RecordingState()
    step = runner.step_classify if step_name == "classify" else runner.step_embed

    assert await step(state) == (0, 0)
    assert probed == ["http://classify/v1" if step_name == "classify" else "http://embed/v1"]
    assert runner.results["ai_steps_skipped"] == [step_name]
    assert state.completed == [(step_name, {f"{step_name}_skipped": "ai_endpoint_unreachable"})]


async def test_classify_probe_falls_back_to_embedding_url(monkeypatch):
    import pipeline.runtime.orchestrator.steps as steps_module

    probed: list[str] = []
    _unreachable(monkeypatch, probed)
    monkeypatch.setattr(
        steps_module,
        "get_settings",
        lambda: SimpleNamespace(openai_base_url="http://ai/v1", openai_classification_url=None),
    )

    assert await PipelineRunner().step_classify(None) == (0, 0)
    assert probed == ["http://ai/v1"]


async def test_run_completes_with_ai_steps_skipped(monkeypatch):
    """With the AI box down, the run still finishes instead of being marked failed."""
    import pipeline.runtime.orchestrator.steps as steps_module

    _unreachable(monkeypatch, [])
    monkeypatch.setattr(
        steps_module,
        "get_settings",
        lambda: SimpleNamespace(openai_base_url="http://ai/v1", openai_classification_url=None),
    )

    events: list[tuple[str, object]] = []

    class _State:
        def __init__(self, run_id=None):
            self.run_id = run_id

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return None

        async def start_run(self):
            events.append(("start", None))

        async def mark_step_complete(self, step, results=None):
            events.append((step, results))

        async def mark_completed(self, results):
            events.append(("completed", dict(results)))

        async def mark_failed(self, error, step):
            events.append(("failed", step))

    async def _no_incomplete(*_a, **_k):
        return None

    @asynccontextmanager
    async def _lock():
        yield

    runner = PipelineRunner(
        state_manager_class=_State,
        get_incomplete_run_func=_no_incomplete,
        get_resumable_run_func=_no_incomplete,
        sync_lock_factory=_lock,
    )
    ingest = IngestResult.empty(uuid4())

    async def _ingest(_state):
        return ingest

    async def _finalize(_state, _ingest):
        return 0

    async def _cleanup(*_a, **_k):
        return 0

    runner.step_ingest = _ingest
    runner.finalize_sync = _finalize
    runner.step_cleanup = _cleanup

    results = await runner.run()

    assert ("failed", "classify") not in events and ("failed", "embed") not in events
    assert results["ai_steps_skipped"] == ["embed", "classify"]
    assert events[-1][0] == "completed"


@pytest.mark.parametrize("step_name", ["classify", "embed"])
async def test_explicit_ai_step_fails_when_endpoint_unreachable(monkeypatch, step_name):
    """`--step classify|embed` and admin step commands must not report success after a skip."""
    from pipeline.runtime import services

    monkeypatch.setattr(services, "cleanup_step_resources", lambda _step: _noop())

    class _Runner:
        results: dict = {"ai_steps_skipped": []}

        async def _skip(self, *_a, **_k):
            self.results["ai_steps_skipped"].append(step_name)
            return 0, 0

        step_classify = _skip
        step_embed = _skip

    args = SimpleNamespace(step=step_name, limit=None, test=False, delete_inactive=False)
    with pytest.raises(services.AIStepSkippedError):
        await services.run_selected_step(_Runner(), args)


async def test_explicit_ai_step_succeeds_after_an_earlier_skip(monkeypatch):
    """A stale skip from an earlier command in the same process must not fail a later success."""
    from pipeline.runtime import services

    monkeypatch.setattr(services, "cleanup_step_resources", lambda _step: _noop())

    class _Runner:
        def __init__(self):
            self.results = {"ai_steps_skipped": ["embed"]}

        async def step_embed(self, _state):
            return 3, 0

    runner = _Runner()
    await services.run_selected_step(
        runner, SimpleNamespace(step="embed", limit=None, test=False, delete_inactive=False)
    )
    assert runner.results["ai_steps_skipped"] == []


async def _noop():
    return None


@pytest.mark.asyncio
async def test_overlap_ai_worker_runs_during_ingest_and_accumulates_counts(monkeypatch):
    import asyncio

    from pipeline.runtime.classify_step import ClassifyStepResult
    from pipeline.runtime.orchestrator import steps as steps_module

    release_ingest = asyncio.Event()
    overlap_ran = asyncio.Event()
    embed_calls = []
    classify_calls = []

    async def _fake_fetch_and_ingest(**_kwargs):
        await asyncio.wait_for(release_ingest.wait(), timeout=5)
        return _ingest_result(total=10)

    async def _fake_generate_embeddings(**kwargs):
        embed_calls.append(kwargs)
        return 5, 0

    class _FakeSessionCtx:
        async def __aenter__(self):
            return SimpleNamespace()

        async def __aexit__(self, *_a):
            return None

    async def _fake_run_classify_step(**kwargs):
        classify_calls.append(kwargs)
        overlap_ran.set()
        release_ingest.set()
        return ClassifyStepResult(success_count=4, error_count=0, processed_count=4, local_count=3)

    monkeypatch.setattr(steps_module, "fetch_and_ingest", _fake_fetch_and_ingest)
    monkeypatch.setattr(steps_module, "generate_embeddings", _fake_generate_embeddings)
    monkeypatch.setattr(steps_module, "run_classify_step", _fake_run_classify_step)
    monkeypatch.setattr(steps_module, "AsyncSessionLocal", _FakeSessionCtx)
    monkeypatch.setattr(steps_module, "get_local_classifier", lambda: object())
    monkeypatch.setattr(steps_module, "get_classifier", lambda: object())
    monkeypatch.setattr(steps_module, "_create_ephemeral_embedder", lambda: object())
    monkeypatch.setattr(steps_module, "reset_classifier_async", _noop)
    monkeypatch.setattr(steps_module, "reset_local_classifier", lambda: None)
    monkeypatch.setattr(steps_module, "trim_process_memory", lambda: None)

    runner = PipelineRunner()
    runner.config.pipeline.overlap_ai_poll_seconds = 0.01
    runner._overlap_ai_during_ingest = True

    result = await runner.step_ingest(None)

    assert overlap_ran.is_set()
    assert result.total_fetched == 10
    assert embed_calls and embed_calls[0]["log_exact_remaining"] is False
    assert classify_calls and classify_calls[0]["ephemeral_embedder"] is not None
    assert runner._bg_embed_success == 5
    assert runner._bg_classify_success == 4
    assert runner._bg_classify_local == 3


@pytest.mark.asyncio
async def test_overlap_ai_worker_error_never_fails_ingest(monkeypatch):
    import asyncio

    from pipeline.runtime.orchestrator import steps as steps_module

    release_ingest = asyncio.Event()

    async def _fake_fetch_and_ingest(**_kwargs):
        await asyncio.wait_for(release_ingest.wait(), timeout=5)
        return _ingest_result(total=3)

    async def _boom(**_kwargs):
        release_ingest.set()
        raise RuntimeError("gpu exploded")

    monkeypatch.setattr(steps_module, "fetch_and_ingest", _fake_fetch_and_ingest)
    monkeypatch.setattr(steps_module, "generate_embeddings", _boom)
    monkeypatch.setattr(steps_module, "get_local_classifier", lambda: None)
    monkeypatch.setattr(steps_module, "get_classifier", lambda: None)
    monkeypatch.setattr(steps_module, "reset_classifier_async", _noop)
    monkeypatch.setattr(steps_module, "reset_local_classifier", lambda: None)
    monkeypatch.setattr(steps_module, "trim_process_memory", lambda: None)

    runner = PipelineRunner()
    runner.config.pipeline.overlap_ai_poll_seconds = 0.01
    runner._overlap_ai_during_ingest = True

    result = await runner.step_ingest(None)
    assert result.total_fetched == 3


@pytest.mark.asyncio
async def test_run_does_not_adopt_a_run_while_another_process_holds_the_run_lock(busy_run_lock):
    looked_up = []

    async def _incomplete():
        looked_up.append(1)
        return SimpleNamespace(id="live-run", step_completed=None, started_at="now")

    started = []
    runner = PipelineRunner(
        state_manager_class=lambda run_id=None: started.append(run_id),
        get_incomplete_run_func=_incomplete,
        sync_lock_factory=_no_sync_lock,
    )

    results = await runner.run()

    assert looked_up == []
    assert started == []
    assert results["skipped_reason"] == "another pipeline run is active"
    assert len(busy_run_lock) == 1 and busy_run_lock[0].closed


@pytest.mark.asyncio
async def test_run_resumes_a_stale_running_row_once_the_lock_is_free():
    """A crashed process leaves a `running` row but no lock; the next run resumes it."""
    resumed = []

    async def _incomplete():
        return SimpleNamespace(id="stale-run", step_completed="cleanup", started_at="now")

    _FakeState = make_fake_state(default_run_id="stale-run", on_init=resumed.append, resume_walker=True)

    async def _ok(*_a, **_k):
        return 0

    async def _ok_pair(*_a, **_k):
        return 0, 0

    runner = PipelineRunner(
        state_manager_class=_FakeState,
        get_incomplete_run_func=_incomplete,
        sync_lock_factory=_no_sync_lock,
    )
    runner.step_cleanup = _ok
    runner.step_embed = _ok_pair
    runner.step_classify = _ok_pair

    await runner.run()

    assert resumed == ["stale-run"]


@pytest.mark.asyncio
async def test_dry_run_does_not_take_the_run_lock(busy_run_lock):
    async def _none():
        return None

    runner = PipelineRunner(dry_run=True, get_incomplete_run_func=_none, sync_lock_factory=_no_sync_lock)

    async def _ok(*_a, **_k):
        return 0

    async def _ok_pair(*_a, **_k):
        return 0, 0

    async def _ingest(*_a, **_k):
        return _ingest_result()

    runner.step_ingest = _ingest
    runner.finalize_sync = _ok
    runner.step_cleanup = _ok
    runner.step_embed = _ok_pair
    runner.step_classify = _ok_pair

    results = await runner.run()

    assert busy_run_lock == []
    assert "skipped_reason" not in results


@pytest.mark.asyncio
async def test_overlap_sweeps_receive_the_stop_event_and_ingest_waits_for_them(monkeypatch):
    """The background sweeps must see the same event ingest sets when it finishes."""
    import asyncio

    from pipeline.runtime.classify_step import ClassifyStepResult
    from pipeline.runtime.orchestrator import steps as steps_module

    release_ingest = asyncio.Event()
    events = {}

    async def _fake_fetch_and_ingest(**_kwargs):
        await asyncio.wait_for(release_ingest.wait(), timeout=5)
        return _ingest_result(total=1)

    async def _fake_generate_embeddings(**kwargs):
        events["embed"] = kwargs["stop_event"]
        return 0, 0

    class _FakeSessionCtx:
        async def __aenter__(self):
            return SimpleNamespace()

        async def __aexit__(self, *_a):
            return None

    async def _fake_run_classify_step(**kwargs):
        events["classify"] = kwargs["stop_event"]
        release_ingest.set()
        return ClassifyStepResult(success_count=0, error_count=0, processed_count=0)

    monkeypatch.setattr(steps_module, "fetch_and_ingest", _fake_fetch_and_ingest)
    monkeypatch.setattr(steps_module, "generate_embeddings", _fake_generate_embeddings)
    monkeypatch.setattr(steps_module, "run_classify_step", _fake_run_classify_step)
    monkeypatch.setattr(steps_module, "AsyncSessionLocal", _FakeSessionCtx)
    monkeypatch.setattr(steps_module, "get_local_classifier", lambda: object())
    monkeypatch.setattr(steps_module, "get_classifier", lambda: object())
    monkeypatch.setattr(steps_module, "_create_ephemeral_embedder", lambda: object())
    monkeypatch.setattr(steps_module, "reset_classifier_async", _noop)
    monkeypatch.setattr(steps_module, "reset_local_classifier", lambda: None)
    monkeypatch.setattr(steps_module, "trim_process_memory", lambda: None)

    runner = PipelineRunner()
    runner.config.pipeline.overlap_ai_poll_seconds = 0.01
    runner._overlap_ai_during_ingest = True

    await runner.step_ingest(None)

    assert isinstance(events["embed"], asyncio.Event)
    assert events["embed"] is events["classify"]
    assert events["embed"].is_set()  # set once ingest finished


def _ingest_with_boards(fetched: int, incomplete: int) -> IngestResult:
    return IngestResult(
        sync_id=uuid4(),
        total_fetched=0,
        source_counts={"greenhouse": 0},
        fetch_error_counts={"greenhouse": incomplete},
        source_complete={"greenhouse": incomplete == 0},
        boards_fetched=fetched,
        boards_incomplete=incomplete,
        boards_failed=incomplete,
    )


@pytest.mark.parametrize(
    ("fetched", "incomplete", "fails"),
    [(10, 10, True), (10, 9, True), (10, 8, False), (10, 0, False), (0, 0, False)],
)
@pytest.mark.asyncio
async def test_ingest_fails_the_run_when_nearly_every_board_failed(monkeypatch, fetched, incomplete, fails):
    from pipeline.runtime.orchestrator import steps as steps_module

    async def _fetch(**_kwargs):
        return _ingest_with_boards(fetched, incomplete)

    monkeypatch.setattr(steps_module, "fetch_and_ingest", _fetch)
    monkeypatch.setattr(steps_module, "trim_process_memory", lambda: None)
    completed_steps = []
    state = make_fake_state(on_step_complete=completed_steps.append)()
    runner = PipelineRunner()
    assert runner.config.sync.max_failed_board_ratio == 0.9

    if fails:
        with pytest.raises(steps_module.IngestMostlyFailedError, match="failed or were incomplete"):
            await runner.step_ingest(state)
        assert completed_steps == []
    else:
        await runner.step_ingest(state)
        assert completed_steps == ["ingest"]


@pytest.mark.asyncio
async def test_a_run_where_every_board_failed_is_recorded_failed_not_completed():
    completed = []
    fake_state = make_fake_state()()

    async def _mark_completed(_results=None):
        completed.append(True)

    fake_state.mark_completed = _mark_completed

    async def _no_incomplete_run():
        return None

    async def _ingest(*_a, **_k):
        from pipeline.runtime.orchestrator.steps import IngestMostlyFailedError

        raise IngestMostlyFailedError("every board failed")

    runner = PipelineRunner(
        state_manager_class=lambda run_id=None: fake_state,
        get_incomplete_run_func=_no_incomplete_run,
        sync_lock_factory=_no_sync_lock,
    )
    runner.step_ingest = _ingest

    with pytest.raises(Exception, match="every board failed"):
        await runner.run()

    assert fake_state.failed_step == "ingest"
    assert completed == []  # so it never counts towards sync.board_stale_runs


def test_the_failed_board_ratio_is_configurable_and_validated():
    from pydantic import ValidationError

    from pipeline.infra.pipeline_config import SyncConfig

    assert SyncConfig().max_failed_board_ratio == 0.9
    assert SyncConfig(max_failed_board_ratio=1.0).max_failed_board_ratio == 1.0
    for bad in (0, -0.1, 1.5):
        with pytest.raises(ValidationError):
            SyncConfig(max_failed_board_ratio=bad)


def test_pipeline_yaml_sets_the_failed_board_ratio():
    from pipeline.infra.pipeline_config import get_config

    assert get_config().sync.max_failed_board_ratio == 0.9


@pytest.mark.asyncio
@pytest.mark.parametrize("process_all", [True, False])
async def test_cleanup_dry_run_counts_the_fill_only_for_a_full_pass(monkeypatch, process_all):
    from pipeline.runtime.orchestrator import steps

    calls = []

    async def _fill(_session, **kwargs):
        calls.append(kwargs)
        return 7

    async def _must_not_run(**_kwargs):
        raise AssertionError("a dry run must not clean up")

    class _DummySessionCtx:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr(steps, "AsyncSessionLocal", lambda: _DummySessionCtx())
    monkeypatch.setattr(steps, "fill_filter_fields", _fill)
    monkeypatch.setattr(steps, "cleanup_locations", _must_not_run)
    runner = PipelineRunner(dry_run=True, process_all=process_all)

    assert await runner.step_cleanup(None, limit=5) == 0
    assert calls == ([{"since": None, "limit": 5, "dry_run": True}] if process_all else [])


@pytest.mark.asyncio
@pytest.mark.parametrize(("next_run_id", "kept"), [("run-1", True), ("run-2", False)])
async def test_rejected_jobs_are_remembered_only_while_the_same_run_is_resumed(next_run_id, kept):
    """A classify step that failed on an outage and is resumed must not count a second rejection."""
    run_ids = iter(["run-1", next_run_id])
    seen_at_start: list[set] = []

    async def _incomplete():
        return SimpleNamespace(id="any", step_completed="embed", started_at="now")

    runner = PipelineRunner(
        state_manager_class=lambda run_id=None: make_fake_state(default_run_id=next(run_ids))(),
        get_incomplete_run_func=_incomplete,
        sync_lock_factory=_no_sync_lock,
    )

    async def _classify(_state, limit=None):
        seen_at_start.append(set(runner._classify_rejected_ids))
        runner._classify_rejected_ids.add("rejected-job")
        if len(seen_at_start) == 1:
            raise RuntimeError("endpoint down")
        return 0, 0

    runner.step_classify = _classify

    with pytest.raises(RuntimeError, match="endpoint down"):
        await runner.run()
    runner.run_id = None  # what an admin command leaves behind when it restores the runner
    await runner.run()

    assert seen_at_start == [set(), {"rejected-job"} if kept else set()]


@pytest.mark.asyncio
async def test_an_explicit_classify_step_tries_jobs_an_earlier_run_rejected(monkeypatch):
    from pipeline.runtime import services

    monkeypatch.setattr(services, "cleanup_step_resources", lambda _step: _noop())
    runner = PipelineRunner()
    runner._classify_rejected_ids.add("rejected-job")
    runner._rejected_ids_run_id = "run-1"
    seen: list[set] = []

    async def _classify(_state, limit=None):
        seen.append(set(runner._classify_rejected_ids))
        return 0, 0

    runner.step_classify = _classify

    await services.run_selected_step(
        runner, SimpleNamespace(step="classify", limit=None, test=False, delete_inactive=False)
    )

    assert seen == [set()]
    assert runner._rejected_ids_run_id is None  # so a later resume of run-1 does not adopt this step's ids


@pytest.mark.asyncio
async def test_state_session_is_closed_if_start_run_raises():
    entered = 0
    exited = 0

    class _FailingStartState:
        def __init__(self, run_id=None):
            self.run_id = run_id

        async def __aenter__(self):
            nonlocal entered
            entered += 1
            return self

        async def __aexit__(self, *_args):
            nonlocal exited
            exited += 1

        async def start_run(self):
            raise RuntimeError("db error during start_run")

    async def _no_incomplete():
        return None

    runner = PipelineRunner(
        state_manager_class=_FailingStartState,
        get_incomplete_run_func=_no_incomplete,
        sync_lock_factory=_no_sync_lock,
    )

    with pytest.raises(RuntimeError, match="db error during start_run"):
        await runner.run()

    assert (entered, exited) == (1, 1)


@pytest.mark.asyncio
async def test_resumed_run_preserves_persisted_earlier_step_metadata_on_completion():
    import json

    prior_results = {
        "jobs_fetched": 42,
        "jobs_changed": 5,
        "source_counts": {"greenhouse": 42},
        "source_complete": {"greenhouse": True},
        "sync_id": "00000000-0000-0000-0000-000000000001",
        "jobs_marked_inactive": 17,
        "boards_retired": 3,
        "orphans_swept": 9,
        "bootstrap_completed": True,
        "sync_skipped_reasons": ["guard triggered"],
        "embed_skipped": "ai_endpoint_unreachable",
        "ai_steps_skipped": ["embed"],
    }
    completed_payloads: list[dict] = []

    class _RecordingState:
        def __init__(self, run_id=None):
            self.run_id = run_id

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def start_run(self):
            return self.run_id

        async def mark_completed(self, results=None):
            completed_payloads.append(dict(results or {}))

    async def _incomplete():
        return SimpleNamespace(
            id="run-resume-meta",
            step_completed="embed",
            started_at="now",
            results=json.dumps(prior_results),
        )

    runner = PipelineRunner(
        state_manager_class=_RecordingState,
        get_incomplete_run_func=_incomplete,
        sync_lock_factory=_no_sync_lock,
    )

    async def _classify(_state, limit=None):
        runner.results["jobs_classified_locally"] = 4
        return 10, 0

    runner.step_classify = _classify

    await runner.run()

    assert len(completed_payloads) == 1
    saved = completed_payloads[0]
    assert saved["jobs_fetched"] == 42
    assert saved["jobs_marked_inactive"] == 17
    assert saved["boards_retired"] == 3
    assert saved["orphans_swept"] == 9
    assert saved["bootstrap_completed"] is True
    assert saved["sync_skipped_reasons"] == ["guard triggered"]
    assert saved["embed_skipped"] == "ai_endpoint_unreachable"
    assert saved["ai_steps_skipped"] == ["embed"]
    assert saved["jobs_classified"] == 10
    assert saved["jobs_classified_locally"] == 4
