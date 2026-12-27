"""Regression tests for embedding batch selection."""

import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from internnexus_core.embedding import EmbeddingError, RateLimitError
from internnexus_core.text import clean_text_for_embedding, embedding_input_hash
from pipeline.stages.embeddings import batch_embedder
from pipeline.repositories.job_text_sql import embedding_candidate_text_sql


def test_clean_text_code_fence_only_body_is_too_short():
    raw_text = "```\nxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\n```"

    assert len(clean_text_for_embedding(raw_text)) == 29


def test_embedding_candidate_sql_strips_code_fence_markers():
    compiled = str(
        embedding_candidate_text_sql().compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )

    assert "```[a-zA-Z0-9_+-]*" in compiled
    assert "replace(" in compiled.lower()


@pytest.mark.asyncio
async def test_process_batch_marks_too_short_jobs_as_embedding_skipped(monkeypatch, tmp_path):
    """Too-short jobs get a skip marker via a single multi-row UPDATE.

    Asserts against the real compiled statement rather than a stubbed `update()`,
    so the test stays honest about the SQL actually sent.
    """
    # Keep the skipped-jobs log out of the real logs directory.
    monkeypatch.setattr(
        batch_embedder,
        "get_config",
        lambda: SimpleNamespace(
            embeddings=SimpleNamespace(api_batch_size=32),
            logging=SimpleNamespace(logs_dir=tmp_path),
        ),
    )
    updates = []
    commits = 0

    class _CaptureDb:
        async def execute(self, stmt):
            updates.append(stmt)

        async def commit(self):
            nonlocal commits
            commits += 1

    job_id = uuid4()
    job = SimpleNamespace(
        id=job_id,
        description_text="```\nxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\n```",
        company="Acme",
        title="Tiny",
        apply_url="https://example.com/job",
    )

    success, errors, skipped, failed = await batch_embedder._process_batch(
        _CaptureDb(),
        [job],
        embedder=SimpleNamespace(),
        batch_num=1,
    )

    assert (success, errors, skipped, failed) == (0, 0, 1, [])
    assert commits == 1
    assert len(updates) == 1

    compiled = updates[0].compile(dialect=postgresql.dialect())
    sql = " ".join(str(compiled).split())
    assert "UPDATE jobs SET embedding_skip_reason=" in sql
    assert "FROM (VALUES" in sql
    assert "WHERE jobs.id = v.id" in sql

    params = compiled.params
    assert job_id in params.values()
    assert "too_short" in params.values()
    assert params["embedding_skipped_at"] is not None


@pytest.mark.asyncio
async def test_embedding_candidate_selection_is_limited_to_active_jobs():
    class _CaptureDb:
        async def execute(self, statement):
            self.statement = statement

            class _Result:
                class _Scalars:
                    def all(self):
                        return []

                def scalars(self):
                    return self._Scalars()

            return _Result()

    db = _CaptureDb()

    await batch_embedder._fetch_job_ids_batch(db, 10)
    sql = str(db.statement.compile(dialect=postgresql.dialect()))

    assert "jobs.is_active IS true" in sql
    assert "jobs.posted_at IS NULL" in sql
    assert "jobs.posted_at >=" in sql


class _SavepointDb:
    """Minimal AsyncSession double supporting begin_nested/commit/expunge_all."""

    def __init__(self):
        self.commits = 0
        self.savepoints_rolled_back = 0

    def begin_nested(self):
        db = self

        class _Ctx:
            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                if exc_type is not None:
                    db.savepoints_rolled_back += 1
                return False

        return _Ctx()

    async def commit(self):
        self.commits += 1

    def expunge_all(self):
        return None


def _jobs(n):
    return [
        SimpleNamespace(
            id=uuid4(),
            company="Acme",
            title=f"T{i}",
            description_text=f"A sufficiently detailed role description number {i} for embedding.",
            embedding_input_hash=None,
        )
        for i in range(n)
    ]


def _config(monkeypatch, size=32):
    monkeypatch.setattr(
        batch_embedder,
        "get_config",
        lambda: SimpleNamespace(embeddings=SimpleNamespace(api_batch_size=size)),
    )


@pytest.mark.asyncio
async def test_permanent_batch_failure_isolates_bad_item_and_marks_skip(monkeypatch):
    from internnexus_core.embedding import EmbeddingError

    _config(monkeypatch)
    monkeypatch.setattr(batch_embedder, "_log_failed_job", lambda *a, **k: None)
    jobs = _jobs(4)
    texts = [j.description_text for j in jobs]
    bad = texts[2]
    calls = []

    async def _embed_many(batch, *, batch_size):
        calls.append(list(batch))
        if bad in batch:
            raise EmbeddingError("input too long", retryable=False)
        return [[0.1] * 3 for _ in batch]

    statements = []

    class _Db(_SavepointDb):
        async def execute(self, statement):
            statements.append(statement)
            return SimpleNamespace(rowcount=3 if len(statements) == 1 else 1)

    db = _Db()
    success, errors, failed = await batch_embedder._embed_and_save(
        db, jobs, texts, SimpleNamespace(embed_many=_embed_many), 1, 0
    )

    assert success == 3
    assert errors == 1
    assert failed == []
    assert calls[0] == texts  # whole batch first, then one call per item
    assert [c for c in calls[1:]] == [[t] for t in texts]
    skip_sql = statements[-1].compile(dialect=postgresql.dialect())
    assert batch_embedder.SKIP_REASON_PERMANENT_ERROR in skip_sql.params.values()
    assert jobs[2].id in skip_sql.params.values()
    assert db.commits == 1


@pytest.mark.asyncio
async def test_provider_wide_permanent_failure_does_not_mark_skip(monkeypatch):
    """A bad API key / model (401/404 are non-retryable) must not skip healthy jobs forever."""
    from internnexus_core.embedding import EmbeddingError

    _config(monkeypatch)
    monkeypatch.setattr(batch_embedder, "_log_failed_job", lambda *a, **k: None)
    jobs = _jobs(4)
    texts = [j.description_text for j in jobs]

    async def _embed_many(batch, *, batch_size):
        raise EmbeddingError("OpenAI-compatible API request failed. Status: 401.", retryable=False)

    statements = []

    class _Db(_SavepointDb):
        async def execute(self, statement):
            statements.append(statement)
            return SimpleNamespace(rowcount=0)

    db = _Db()
    success, errors, failed = await batch_embedder._embed_and_save(
        db, jobs, texts, SimpleNamespace(embed_many=_embed_many), 1, 0
    )

    assert success == 0
    assert errors == 4
    assert statements == []  # no embedding write and, crucially, no skip marker


@pytest.mark.asyncio
async def test_retryable_failure_is_not_isolated_or_skipped(monkeypatch):
    from internnexus_core.embedding import RateLimitError

    _config(monkeypatch)
    jobs = _jobs(3)
    calls = []

    async def _embed_many(batch, *, batch_size):
        calls.append(list(batch))
        raise RateLimitError("429")

    db = _SavepointDb()
    db.execute = None  # no DB writes expected
    success, errors, failed = await batch_embedder._embed_and_save(
        db, jobs, [j.description_text for j in jobs], SimpleNamespace(embed_many=_embed_many), 1, 0
    )

    assert (success, errors) == (0, 0)
    assert {job_id for job_id, _ in failed} == {j.id for j in jobs}
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_db_failure_loses_only_that_sub_batch(monkeypatch):
    _config(monkeypatch, size=2)
    jobs = _jobs(4)

    async def _embed_many(batch, *, batch_size):
        return [[0.1] * 3 for _ in batch]

    class _Db(_SavepointDb):
        n = 0

        async def execute(self, statement):
            self.n += 1
            if self.n == 1:
                raise RuntimeError("deadlock")
            return SimpleNamespace(rowcount=2)

    db = _Db()
    success, errors, failed = await batch_embedder._embed_and_save(
        db, jobs, [j.description_text for j in jobs], SimpleNamespace(embed_many=_embed_many), 1, 0
    )

    assert success == 2
    assert errors == 2
    assert failed == []  # a DB error is not a retryable embedding error
    assert db.savepoints_rolled_back == 1
    assert db.commits == 1


@pytest.mark.asyncio
async def test_embedding_write_is_guarded_against_stale_or_inactive_jobs(monkeypatch):
    statements = []

    class _Db(_SavepointDb):
        async def execute(self, statement):
            statements.append(statement)
            return SimpleNamespace(rowcount=0)

    async def _embed_many(_texts, *, batch_size):
        return [[0.1, 0.2, 0.3]]

    monkeypatch.setattr(
        batch_embedder,
        "get_config",
        lambda: SimpleNamespace(embeddings=SimpleNamespace(api_batch_size=10)),
    )
    job = SimpleNamespace(
        id=uuid4(),
        title="Backend Engineer",
        description_text="A sufficiently detailed role description for safe embedding writes.",
        # Hash in the pre-title format: the write must still be allowed.
        embedding_input_hash=embedding_input_hash("A sufficiently detailed role description for safe embedding writes."),
    )

    success, errors, failed = await batch_embedder._embed_and_save(
        _Db(),
        [job],
        [job.description_text],
        embedder=SimpleNamespace(embed_many=_embed_many),
        batch_num=1,
        retry_attempt=0,
    )

    assert (success, errors, failed) == (0, 0, [])
    sql = str(statements[0].compile(dialect=postgresql.dialect()))
    assert "jobs.is_active IS true" in sql
    assert "jobs.description_embedding IS NULL" in sql
    assert "jobs.embedding_skip_reason IS NULL" in sql
    assert "jobs.embedding_input_hash" in sql
    # Unchanged-since-read is checked against the hash as read, not the new one.
    assert "jobs.embedding_input_hash IS NOT DISTINCT FROM v.read_hash" in sql


@pytest.mark.asyncio
async def test_rejected_api_key_stops_instead_of_recording_per_job(monkeypatch):
    """401/403 is a configuration error: raise, log nothing per job, mark nothing."""
    from internnexus_core.embedding import EmbeddingAuthError

    _config(monkeypatch)
    logged = []
    monkeypatch.setattr(batch_embedder, "_log_failed_job", lambda *a, **k: logged.append(a))
    jobs = _jobs(4)

    async def _embed_many(batch, *, batch_size):
        raise EmbeddingAuthError("Embedding endpoint rejected the request (401)")

    statements = []

    class _Db(_SavepointDb):
        async def execute(self, statement):
            statements.append(statement)
            return SimpleNamespace(rowcount=0)

    with pytest.raises(EmbeddingAuthError):
        await batch_embedder._embed_and_save(
            _Db(), jobs, [j.description_text for j in jobs], SimpleNamespace(embed_many=_embed_many), 1, 0
        )

    assert statements == []
    assert logged == []


@pytest.mark.asyncio
async def test_auth_error_during_per_item_fallback_never_marks_skip(monkeypatch):
    """Even after some items embedded, a 401 on another item must not become embedding_permanent_error."""
    from internnexus_core.embedding import EmbeddingAuthError, EmbeddingError

    _config(monkeypatch)
    logged = []
    monkeypatch.setattr(batch_embedder, "_log_failed_job", lambda *a, **k: logged.append(a))
    jobs = _jobs(3)
    texts = [j.description_text for j in jobs]

    async def _embed_many(batch, *, batch_size):
        if len(batch) > 1:
            raise EmbeddingError("input too long", retryable=False)
        if batch[0] == texts[1]:
            raise EmbeddingAuthError("403")
        return [[0.1] * 3]

    statements = []

    class _Db(_SavepointDb):
        async def execute(self, statement):
            statements.append(statement)
            return SimpleNamespace(rowcount=1)

    with pytest.raises(EmbeddingAuthError):
        await batch_embedder._embed_and_save(_Db(), jobs, texts, SimpleNamespace(embed_many=_embed_many), 1, 0)

    assert statements == []
    assert logged == []


@pytest.mark.asyncio
async def test_pending_estimate_skips_the_regex_cleanup_but_keeps_the_filters(monkeypatch):
    monkeypatch.setattr(
        batch_embedder,
        "get_config",
        lambda: SimpleNamespace(embeddings=SimpleNamespace(matchable_within_days=120)),
    )
    statements = []

    class _Db:
        async def execute(self, statement):
            statements.append(statement)
            return SimpleNamespace(scalar=lambda: 7)

    assert await batch_embedder._get_pending_count_estimate(_Db()) == 7
    assert await batch_embedder._get_remaining_count(_Db()) == 7

    estimate_sql, exact_sql = (str(s.compile(dialect=postgresql.dialect())) for s in statements)
    for sql in (estimate_sql, exact_sql):
        assert "jobs.is_active IS true" in sql
        assert "jobs.description_embedding IS NULL" in sql
        assert "jobs.embedding_skip_reason IS NULL" in sql
        assert "jobs.posted_at" in sql
    assert "octet_length(jobs.description_text)" in estimate_sql
    assert "regexp_replace" not in estimate_sql
    assert "regexp_replace" in exact_sql


def test_embedding_update_rows_are_written_in_id_order():
    """Multi-row UPDATEs lock rows in id order, like the classify update and the ingest upsert."""
    from uuid import UUID

    low, high = UUID(int=1), UUID(int=2)
    stmt = batch_embedder._embedding_update_stmt(
        [(high, [0.1], "hash-high", None), (low, [0.2], "hash-low", None)]
    )

    params = stmt.compile(dialect=postgresql.dialect()).params
    ids = [value for value in params.values() if isinstance(value, UUID)]
    assert ids == [low, high]


@pytest.mark.asyncio
async def test_skip_markers_are_written_in_id_order():
    from uuid import UUID

    statements = []

    class _Db:
        async def execute(self, statement):
            statements.append(statement)

    low, high = UUID(int=1), UUID(int=2)
    await batch_embedder._mark_jobs_skipped(_Db(), [(high, "too_short"), (low, "empty_text")])

    params = statements[0].compile(dialect=postgresql.dialect()).params
    ids = [value for value in params.values() if isinstance(value, UUID)]
    assert ids == [low, high]


@pytest.mark.asyncio
async def test_fetch_jobs_projects_only_embedding_and_retry_fields():
    class CaptureDb:
        async def execute(self, stmt):
            sql = str(stmt.compile(dialect=postgresql.dialect()))
            columns = sql.partition("FROM")[0].removeprefix("SELECT ").strip().split(", ")
            assert set(columns) == {
                "jobs.id",
                "jobs.title",
                "jobs.company",
                "jobs.description_text",
                "jobs.embedding_input_hash",
            }
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))

    assert await batch_embedder._fetch_jobs_by_ids(CaptureDb(), [uuid4()]) == []


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (RateLimitError("limited"), ("rate_limit", True)),
        (EmbeddingError("retry", retryable=True), ("embedding_error", True)),
        (EmbeddingError("permanent"), ("embedding_error", False)),
        (asyncio.TimeoutError(), ("timeout", True)),
        (TimeoutError(), ("timeout", True)),
        (asyncio.CancelledError(), ("cancelled", False)),
        (RuntimeError("unknown"), ("unknown", True)),
        (ValueError("unknown"), ("unknown", True)),
        (OSError("unknown"), ("unknown", True)),
        (Exception("unknown"), ("unknown", True)),
    ],
)
def test_classify_error_maps_types_and_retryability(error: BaseException, expected: tuple[str, bool]) -> None:
    from pipeline.stages.embeddings.batch_records import classify_error

    assert classify_error(error) == expected


def test_empty_and_short_jobs_are_skipped_and_logged(tmp_path, monkeypatch) -> None:
    import json

    monkeypatch.setattr(
        batch_embedder,
        "get_config",
        lambda: SimpleNamespace(
            logging=SimpleNamespace(logs_dir=tmp_path),
            embeddings=SimpleNamespace(api_batch_size=16),
        ),
    )
    jobs = [
        SimpleNamespace(
            id=uuid4(),
            description_text="",
            company="Acme",
            title="Empty",
            apply_url="https://example.com/empty",
        ),
        SimpleNamespace(
            id=uuid4(),
            description_text="short",
            company="Acme",
            title="Short",
            apply_url="https://example.com/short",
        ),
        SimpleNamespace(
            id=uuid4(),
            description_text="A sufficiently detailed role description for embedding.",
            company="Acme",
            title="Valid",
            apply_url="https://example.com/valid",
        ),
    ]

    valid_jobs, texts, skipped = batch_embedder._prepare_job_texts(jobs)

    assert valid_jobs == [jobs[2]]
    assert texts == ["Valid A sufficiently detailed role description for embedding."]
    assert [reason for _job_id, reason in skipped] == ["empty_text", "too_short"]
    records = [json.loads(line) for line in batch_embedder._get_skipped_jobs_log_path().read_text().splitlines()]
    assert [record["reason"] for record in records] == ["empty_text", "too_short"]


def test_permanent_embedding_error_is_counted_and_logged(tmp_path, monkeypatch) -> None:
    import json

    monkeypatch.setattr(
        batch_embedder,
        "get_config",
        lambda: SimpleNamespace(
            logging=SimpleNamespace(logs_dir=tmp_path),
            embeddings=SimpleNamespace(api_batch_size=16),
        ),
    )
    job = SimpleNamespace(
        id=uuid4(),
        company="Acme",
        title="Failed",
        apply_url="https://example.com/failed",
    )

    result = batch_embedder._handle_batch_error(
        [job],
        EmbeddingError("invalid response", retryable=False),
        batch_num=1,
        retry_attempt=0,
    )

    assert result == (1, [])
    record = json.loads(batch_embedder._get_failed_jobs_log_path().read_text().strip())
    assert record["error_type"] == "embedding_error"
    assert record["will_retry"] is False
