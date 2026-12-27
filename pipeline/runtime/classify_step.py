"""Classification step orchestration logic."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence, Set
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast as type_cast
from uuid import UUID

from internnexus_core.embedding import EmbeddingAuthError, EmbeddingError
from internnexus_core.text import clean_text_for_embedding, job_embedding_text
from pipeline.stages.classification import JobClassifier, LocalJobClassifier
from pipeline.stages.classification.llm_client import (
    MAX_CONSECUTIVE_FAILURES,
    ClassificationError,
    ClassificationUnavailableError,
)
from pipeline.infra.models import Job
from pipeline.infra.job_cache import invalidate_job_detail_cache
from sqlalchemy import String, and_, cast, column, func, or_, select, update, values
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

# Matches batch_embedder.MIN_EMBEDDABLE_TEXT_LENGTH so ephemeral embeddings stay
# on the same input distribution as the stored embeddings used to train the local model.
MIN_EPHEMERAL_TEXT_LENGTH = 30

# Failures that say nothing about the job itself: the request produced no
# answer, or the model left the job out of an otherwise valid batch reply.
# (The classifier now retries omitted jobs individually, so the last reason
# should no longer reach this step; it stays listed as a safeguard.) They do
# not count towards ``max_attempts``, so an LLM outage cannot retire every
# pending job.
_TRANSIENT_REASONS = frozenset(
    {"http_or_timeout_error", "unexpected_error", "empty_response", "missing_batch_result", "llm_unreachable"}
)


@dataclass(frozen=True, slots=True)
class ClassifyStepResult:
    """Result of a classification step.

    Attributes:
        success_count: Number of jobs successfully classified.
        error_count: Number of jobs that failed classification.
        processed_count: Total number of jobs processed.
        local_count: Subset of ``success_count`` classified by the local model.
        rejected_count: Subset of ``error_count`` counted against the job
            (see ``Job.classification_failures``); the rest were deferred.
        stop_error: Set when the LLM endpoint was given up on because it is
            down or rejects our credentials. Jobs that need it stay pending.
    """

    success_count: int
    error_count: int
    processed_count: int
    local_count: int = 0
    ephemeral_embedded_count: int = 0
    rejected_count: int = 0
    stop_error: ClassificationError | None = None


def _pending(max_attempts: int):
    return and_(Job.job_category.is_(None), Job.classification_failures < max_attempts)


def _batch_query(
    batch_limit: int,
    cursor_posted_at: datetime | None,
    cursor_id: object | None,
    max_attempts: int,
    *,
    include_embedding: bool = False,
    only_ids: Sequence[UUID] | None = None,
):
    # embedding_input_hash is the text version the batch was read at; both writes
    # below only apply while it is unchanged (see _apply_batch_classifications).
    columns: list[Any] = [Job.id, Job.title, Job.description_text, Job.posted_at, Job.embedding_input_hash]
    if include_embedding:
        columns.append(Job.description_embedding)
    query = (
        select(*columns)
        .where(_pending(max_attempts))
        .order_by(Job.posted_at.desc().nulls_last(), Job.id.desc())
        .limit(batch_limit)
    )
    if only_ids is not None:
        return query.where(Job.id.in_(only_ids))
    if cursor_id is None:
        return query
    if cursor_posted_at is None:
        return query.where(and_(Job.posted_at.is_(None), Job.id < cursor_id))
    return query.where(
        or_(
            Job.posted_at < cursor_posted_at,
            and_(
                Job.posted_at == cursor_posted_at,
                Job.id < cursor_id,
            ),
            Job.posted_at.is_(None),
        )
    )


async def _pending_ids_except(db: AsyncSession, excluded: Set[UUID], max_attempts: int) -> list[UUID]:
    """Pending job ids in processing order, without ``excluded``.

    Filtered here rather than with ``NOT IN``: after an LLM outage ``excluded``
    can hold the whole backlog, far over the bind parameter limit.
    """
    result = await db.execute(
        select(Job.id).where(_pending(max_attempts)).order_by(Job.posted_at.desc().nulls_last(), Job.id.desc())
    )
    return [job_id for job_id in result.scalars() if job_id not in excluded]


async def _apply_batch_classifications(
    db: AsyncSession, rows, categories_with_reason
) -> tuple[int, int, list[tuple[object | None, str]], list[UUID]]:
    batch_success = 0
    batch_errors = 0
    failed_entries: list[tuple[object | None, str]] = []
    # (id, category, hash of the text as read)
    assignments: list[tuple[UUID, str, str | None]] = []
    rejected: list[tuple[UUID, str | None]] = []
    for row, (category, reason) in zip(rows, categories_with_reason):
        if category:
            assignments.append((type_cast(UUID, row.id), category, row.embedding_input_hash))
            batch_success += 1
        else:
            if row.id is not None:
                failed_entries.append((row.id, reason))
                if reason not in _TRANSIENT_REASONS:
                    rejected.append((type_cast(UUID, row.id), row.embedding_input_hash))
            batch_errors += 1

    # Both writes are keyed on the stored embedding_input_hash still equalling the
    # one read with the batch. Classification overlaps ingest, and the upsert
    # replaces the hash (and clears the category) whenever the title or
    # description changes, so a result computed from the old text is dropped
    # instead of being stored against the new text; the job stays pending. It is
    # picked up again by a later pass, or by the next run if the dropped result was
    # a rejection (see ``rejected_ids`` in run_classify_step). Rows are sorted by id
    # so the AI writes (this and the embedder) take row locks in one order among
    # themselves; the ingest upsert locks in board order, so a deadlock with it is
    # still possible and is retried on the ingest side (see reconcile_board).
    if assignments:
        # One multi-row UPDATE instead of one round trip per job (202,654 in the
        # last measured window). The IS DISTINCT FROM guard matters more than the
        # batching: re-running classification previously rewrote every row even
        # when the category was unchanged, costing a row version and an
        # idx_jobs_category update for nothing.
        assignments.sort(key=lambda item: str(item[0]))
        batch = values(
            column("id", PG_UUID(as_uuid=True)),
            column("category", String),
            column("read_hash", String),
            name="v",
        ).data(assignments)
        await db.execute(
            update(Job)
            .where(Job.id == batch.c.id)
            .where(Job.job_category.is_distinct_from(batch.c.category))
            .where(Job.embedding_input_hash.is_not_distinct_from(batch.c.read_hash))
            .values(job_category=cast(batch.c.category, String))
            .execution_options(synchronize_session=False)
        )

    if rejected:
        rejected.sort(key=lambda item: str(item[0]))
        failed = values(
            column("id", PG_UUID(as_uuid=True)),
            column("read_hash", String),
            name="f",
        ).data(rejected)
        await db.execute(
            update(Job)
            .where(Job.id == failed.c.id)
            .where(Job.job_category.is_(None))
            .where(Job.embedding_input_hash.is_not_distinct_from(failed.c.read_hash))
            .values(classification_failures=Job.classification_failures + 1)
            .execution_options(synchronize_session=False)
        )

    return batch_success, batch_errors, failed_entries, [job_id for job_id, _, _ in assignments]


def _log_batch_failures(failed_entries: list[tuple[object | None, str]]) -> None:
    if not failed_entries:
        return
    sample = ", ".join(f"{job_id}:{reason}" for job_id, reason in failed_entries[:10])
    logger.warning(
        "Classification failed for %d jobs in batch (sample: %s)",
        len(failed_entries),
        sample,
    )


def _log_commit_progress(
    *,
    processed: int,
    total_jobs: int,
    batch_size: int,
    batch_success: int,
    batch_errors: int,
    success: int,
    errors: int,
) -> None:
    batch_success_rate = (batch_success / batch_size) * 100 if batch_size else 0.0
    cumulative_success_rate = (success / processed) * 100 if processed else 0.0
    logger.info(
        (
            "Classification commit progress: %d/%d "
            "(batch_success=%d, batch_errors=%d, batch_success_rate=%.1f%%; "
            "success=%d, errors=%d, cumulative_success_rate=%.1f%%)"
        ),
        processed,
        total_jobs,
        batch_success,
        batch_errors,
        batch_success_rate,
        success,
        errors,
        cumulative_success_rate,
    )


async def _ephemeral_embed_rows(
    rows: Sequence[Any],
    indices: Sequence[int],
    embedder: Any,
    *,
    batch_size: int = 32,
    max_concurrent: int = 4,
) -> tuple[dict[int, list[float]], int]:
    """Compute in-memory embeddings for unembedded rows without persisting them to Postgres.

    Allows >120-day-old jobs (excluded from Postgres vector storage) to flow through
    the local confidence-gated classifier instead of going straight to the LLM.
    Also returns how many requests got no answer (an outage or rate limit, not
    a refused text).
    """
    candidates: list[tuple[int, str]] = []
    for idx in indices:
        row = rows[idx]
        desc = row.description_text or ""
        if len(clean_text_for_embedding(desc)) < MIN_EPHEMERAL_TEXT_LENGTH:
            continue
        text = clean_text_for_embedding(job_embedding_text(row.title or "", desc))
        candidates.append((idx, text))

    if not candidates:
        return {}, 0

    chunk_size = max(1, batch_size)
    chunks = [candidates[i : i + chunk_size] for i in range(0, len(candidates), chunk_size)]
    semaphore = asyncio.Semaphore(max(1, max_concurrent))
    unanswered = 0

    async def _embed_chunk(chunk: list[tuple[int, str]]) -> list[tuple[int, list[float]]]:
        nonlocal unanswered
        async with semaphore:
            texts = [text for _, text in chunk]
            try:
                vectors = await embedder.embed_many(texts, batch_size=len(texts))
            except (asyncio.CancelledError, EmbeddingAuthError):
                raise
            except Exception as exc:  # noqa: BLE001  # fallback cleanly to LLM on transient embed errors
                unanswered += not isinstance(exc, EmbeddingError) or exc.retryable
                logger.warning("Ephemeral embedding chunk (%d jobs) failed; escalating to LLM: %s", len(chunk), exc)
                return []
            if len(vectors) != len(chunk):
                logger.warning(
                    "Ephemeral embedding count mismatch (%d != %d); escalating chunk to LLM",
                    len(vectors),
                    len(chunk),
                )
                return []
            return [(idx, vec) for (idx, _), vec in zip(chunk, vectors, strict=True)]

    embedded_chunks = await asyncio.gather(*(_embed_chunk(chunk) for chunk in chunks))
    result: dict[int, list[float]] = {}
    for pairs in embedded_chunks:
        for idx, vec in pairs:
            result[idx] = vec
    return result, unanswered


async def _classify_rows_with_cascade(
    rows: Sequence[Any],
    *,
    classifier: JobClassifier | None,
    local_classifier: LocalJobClassifier | None,
    confidence_threshold: float,
    ephemeral_embedder: Any | None = None,
    ephemeral_embed_batch_size: int = 32,
    ephemeral_embed_concurrency: int = 4,
) -> tuple[list[tuple[str | None, str]], int, int]:
    """Run local confidence-gated classification first, escalating the rest to the LLM.

    Returns the outcomes, how many rows were embedded in memory, and how many
    requests to do so got no answer.
    """
    if local_classifier is None:
        if classifier is None:
            return [(None, "llm_unreachable")] * len(rows), 0, 0
        inputs = [(row.title, row.description_text or "") for row in rows]
        return await classifier.classify_batch_with_reasons(inputs), 0, 0

    results: list[tuple[str | None, str] | None] = [None] * len(rows)
    embedded_indices: list[int] = []
    embedded_vectors: list[Any] = []
    embedded_titles: list[str] = []
    unembedded_indices: list[int] = []

    for idx, row in enumerate(rows):
        emb = getattr(row, "description_embedding", None)
        if emb is not None:
            embedded_indices.append(idx)
            embedded_vectors.append(emb)
            embedded_titles.append(row.title or "")
        else:
            unembedded_indices.append(idx)

    ephemeral_count = 0
    unanswered = 0
    if unembedded_indices and ephemeral_embedder is not None:
        ephemeral_vectors, unanswered = await _ephemeral_embed_rows(
            rows,
            unembedded_indices,
            ephemeral_embedder,
            batch_size=ephemeral_embed_batch_size,
            max_concurrent=ephemeral_embed_concurrency,
        )
        ephemeral_count = len(ephemeral_vectors)
        for idx in unembedded_indices:
            vec = ephemeral_vectors.get(idx)
            if vec is not None:
                embedded_indices.append(idx)
                embedded_vectors.append(vec)
                embedded_titles.append(rows[idx].title or "")

    if embedded_indices:
        predictions = local_classifier.predict_batch(embedded_vectors, embedded_titles)
        for idx, prediction in zip(embedded_indices, predictions, strict=True):
            if prediction.confidence >= confidence_threshold:
                results[idx] = (prediction.category, "local_ok")

    escalated_indices = [idx for idx, outcome in enumerate(results) if outcome is None]
    if escalated_indices:
        if classifier is not None:
            llm_inputs = [(rows[idx].title, rows[idx].description_text or "") for idx in escalated_indices]
            llm_outcomes = await classifier.classify_batch_with_reasons(llm_inputs)
            for idx, outcome in zip(escalated_indices, llm_outcomes, strict=True):
                results[idx] = outcome
        else:
            for idx in escalated_indices:
                results[idx] = (None, "llm_unreachable")

    outcomes = [outcome if outcome is not None else (None, "empty_response") for outcome in results]
    return outcomes, ephemeral_count, unanswered


async def run_classify_step(
    *,
    db: AsyncSession,
    classifier: JobClassifier | None,
    commit_batch_size: int,
    max_attempts: int = 3,
    limit: int | None = None,
    local_classifier: LocalJobClassifier | None = None,
    confidence_threshold: float = 0.80,
    ephemeral_embedder: Any | None = None,
    ephemeral_embed_batch_size: int = 32,
    embedder_shares_llm_endpoint: bool = False,
    quiet_when_empty: bool = False,
    stop_event: asyncio.Event | None = None,
    rejected_ids: set[UUID] | None = None,
    deferred_ids: set[UUID] | None = None,
) -> ClassifyStepResult:
    """Fetch uncategorized jobs, classify them in batches, and persist updates.

    When ``local_classifier`` is provided, embedded jobs whose calibrated top-1
    confidence meets ``confidence_threshold`` are accepted locally; low-confidence
    and unembedded jobs are escalated to ``classifier`` (or skipped transiently
    when ``classifier`` is ``None``).

    A job the LLM has already rejected ``max_attempts`` times for its current
    title and description is skipped (see ``Job.classification_failures``).

    When ``stop_event`` is set no further group is fetched: the step ends at the
    next batch boundary, leaving the rest pending. The background overlap with
    ingest uses this so it cannot hold the job sync lock for the whole backlog.

    Jobs in ``rejected_ids`` and ``deferred_ids`` are skipped, and jobs this
    call leaves unclassified are added: to the first when the LLM rejected the
    job, to the second otherwise (outage, no answer). The caller
    shares ``rejected_ids`` across a whole run, so one run uses up at most one
    of a job's ``max_attempts``.

    When the LLM endpoint is given up on (``JobClassifier.stop_error``), groups
    already started are finished and committed, the rest are classified by
    ``local_classifier`` only (or left pending without one), and the reason is
    returned as ``stop_error``.

    ``ephemeral_embedder`` is not used again once ``MAX_CONSECUTIVE_FAILURES`` of
    its requests got no answer with none succeeding in between, nor once the LLM endpoint is down when
    ``embedder_shares_llm_endpoint``. Jobs with a stored embedding do not need it.
    """
    excluded = (rejected_ids or set()) | (deferred_ids or set())
    candidate_ids: list[UUID] | None = None
    if excluded:
        candidate_ids = await _pending_ids_except(db, excluded, max_attempts)
        total_available = len(candidate_ids)
    else:
        total_query = select(func.count()).select_from(Job).where(_pending(max_attempts))
        total_result = await db.execute(total_query)
        total_available = int(total_result.scalar() or 0)
    total_jobs = min(limit, total_available) if limit else total_available

    if quiet_when_empty and total_jobs == 0:
        logger.debug("No jobs to classify")
        return ClassifyStepResult(success_count=0, error_count=0, processed_count=0)

    if not quiet_when_empty:
        parked = (
            await db.execute(
                select(func.count())
                .select_from(Job)
                .where(Job.job_category.is_(None), Job.classification_failures >= max_attempts)
            )
        ).scalar()
        if isinstance(parked, int) and parked:
            logger.warning(
                "Skipping %d uncategorized job(s) the LLM rejected %d times; they retry when their "
                "title or description changes, or after a reset (see pipeline/README.md)",
                parked,
                max_attempts,
            )

    if total_jobs == 0:
        logger.info("No jobs to classify")
        return ClassifyStepResult(success_count=0, error_count=0, processed_count=0)

    if local_classifier is not None:
        logger.info(
            "Classifying %d jobs without categories (local confidence threshold=%.2f, ephemeral_embed=%s, llm_fallback=%s)...",
            total_jobs,
            confidence_threshold,
            "enabled" if ephemeral_embedder is not None else "disabled",
            "enabled" if classifier is not None else "unavailable",
        )
    else:
        logger.info("Classifying %d jobs without categories...", total_jobs)

    processed = 0
    fetched = 0
    cursor_posted_at: datetime | None = None
    cursor_id: object | None = None
    success = 0
    local_success = 0
    ephemeral_embedded = 0
    errors = 0
    rejected = 0

    def llm_stop_error() -> ClassificationError | None:
        return getattr(classifier, "stop_error", None)

    unanswered_embeddings = 0

    def usable_embedder() -> Any | None:
        llm_down = isinstance(llm_stop_error(), ClassificationUnavailableError)
        embedding_down = unanswered_embeddings >= MAX_CONSECUTIVE_FAILURES
        return None if embedding_down or (llm_down and embedder_shares_llm_endpoint) else ephemeral_embedder

    async def start_next_group() -> (
        tuple[Sequence[Any], asyncio.Task[tuple[list[tuple[str | None, str]], int, int]]] | None
    ):
        """Fetch the next group and start classifying it without waiting for the result."""
        nonlocal fetched, cursor_posted_at, cursor_id
        rows: Sequence[Any] = []
        while not rows:
            if (
                fetched >= total_jobs
                or (stop_event is not None and stop_event.is_set())
                or (llm_stop_error() is not None and local_classifier is None)
            ):
                return None
            batch_limit = min(commit_batch_size, total_jobs - fetched)
            only_ids = candidate_ids[fetched : fetched + batch_limit] if candidate_ids is not None else None
            batch_result = await db.execute(
                _batch_query(
                    batch_limit,
                    cursor_posted_at,
                    cursor_id,
                    max_attempts,
                    include_embedding=local_classifier is not None,
                    only_ids=only_ids,
                )
            )
            rows = batch_result.all()
            if only_ids is not None:
                # Some may no longer be pending, even all of them: move on to the next ids.
                fetched += len(only_ids)
            elif not rows:
                logger.warning(
                    "Classification stopped early at %d/%d jobs; no more uncategorized rows after cursor %s",
                    fetched,
                    total_jobs,
                    cursor_id,
                )
                return None
            else:
                # The keyset cursor moves on at fetch time, so the next group excludes
                # these rows even before their results are committed.
                fetched += len(rows)
        raw_posted_at = getattr(rows[-1], "posted_at", None)
        cursor_posted_at = raw_posted_at if isinstance(raw_posted_at, datetime) else None
        cursor_id = rows[-1].id
        return rows, asyncio.create_task(
            _classify_rows_with_cascade(
                rows,
                classifier=classifier if llm_stop_error() is None else None,
                local_classifier=local_classifier,
                confidence_threshold=confidence_threshold,
                ephemeral_embedder=usable_embedder(),
                ephemeral_embed_batch_size=ephemeral_embed_batch_size,
            )
        )

    # Two groups overlap: the next one is fetched and classifying (its requests
    # queue on the classifier's shared request slots) while the current one
    # finishes and is committed, so the LLM server is not left idle by the
    # current group's slowest request or by the commit.
    current = await start_next_group()
    upcoming = None
    try:
        while current is not None:
            rows, classification = current
            upcoming = await start_next_group()
            # Release the read-only transaction opened by start_next_group() so
            # no PostgreSQL transaction sits idle across LLM/embedding HTTP waits.
            await db.rollback()
            categories_with_reason, batch_ephemeral, batch_unanswered = await classification
            if batch_ephemeral:
                unanswered_embeddings = 0
            else:
                unanswered_embeddings += batch_unanswered
            ephemeral_embedded += batch_ephemeral

            batch_local = sum(1 for category, reason in categories_with_reason if category and reason == "local_ok")
            batch_success, batch_errors, failed_entries, changed_ids = await _apply_batch_classifications(
                db, rows, categories_with_reason
            )
            success += batch_success
            local_success += batch_local
            errors += batch_errors
            for job_id, reason in failed_entries:
                counted = reason not in _TRANSIENT_REASONS
                rejected += counted
                attempted_ids = rejected_ids if counted else deferred_ids
                if attempted_ids is not None:
                    attempted_ids.add(type_cast(UUID, job_id))
            _log_batch_failures(failed_entries)

            await db.commit()
            await invalidate_job_detail_cache(changed_ids)
            db.expunge_all()
            processed += len(rows)
            _log_commit_progress(
                processed=processed,
                total_jobs=total_jobs,
                batch_size=len(rows),
                batch_success=batch_success,
                batch_errors=batch_errors,
                success=success,
                errors=errors,
            )
            current, upcoming = upcoming, None
    finally:
        # Reached with groups still classifying only on an error or cancellation.
        # Gathering done tasks too retrieves their exceptions, if any.
        leftover = [group[1] for group in (current, upcoming) if group is not None]
        for task in leftover:
            task.cancel()
        if leftover:
            await asyncio.gather(*leftover, return_exceptions=True)

    if local_classifier is not None and processed > 0:
        llm_success = success - local_success
        logger.info(
            "Classification breakdown: %d local (%.1f%%, %d ephemeral-embedded), %d llm, %d errors/deferred",
            local_success,
            (local_success / processed) * 100.0,
            ephemeral_embedded,
            llm_success,
            errors,
        )

    return ClassifyStepResult(
        success_count=success,
        error_count=errors,
        processed_count=processed,
        local_count=local_success,
        ephemeral_embedded_count=ephemeral_embedded,
        rejected_count=rejected,
        stop_error=llm_stop_error(),
    )
