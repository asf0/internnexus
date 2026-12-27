"""Batch processing logic for embedding generation."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import String, cast, column, func, or_, select, update, values
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from internnexus_core.embedding import EmbeddingAuthError
from internnexus_core.text import clean_text_for_embedding, embedding_input_hash, job_embedding_text
from pipeline.infra.daily_json_logger import DailyJsonLogger
from pipeline.infra.db import AsyncSessionLocal
from pipeline.infra.embedding import QueryEmbeddingService as EmbeddingService
from pipeline.infra.models import Job
from pipeline.repositories.job_text_sql import embedding_candidate_text_sql
from pipeline.stages.embeddings.batch_records import BatchResult, classify_error
from pipeline.infra.pipeline_config import get_config

logger = logging.getLogger(__name__)

LOG_FLUSH_BATCH_SIZE = 100
MIN_EMBEDDABLE_TEXT_LENGTH = 30


def _embedding_recency_filter():
    """Restrict embedding candidates to jobs matching can actually return.

    The match query filters candidates to ``matchable_within_days`` after
    vector retrieval (jobs without ``posted_at`` are retained), so embedding
    older rows only adds storage and index churn.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(
        days=get_config().embeddings.matchable_within_days
    )
    return or_(Job.posted_at.is_(None), Job.posted_at >= cutoff)



def _skipped_log_error(error: Exception) -> None:
    logger.debug("Failed to log skipped job: %s", error)


def _failed_log_error(error: Exception) -> None:
    logger.debug("Failed to log failed job: %s", error)


_skipped_logger = DailyJsonLogger(
    directory=lambda: get_config().logging.logs_dir,
    prefix="skipped_jobs",
    on_error=_skipped_log_error,
)
_failed_logger = DailyJsonLogger(
    directory=lambda: get_config().logging.logs_dir,
    prefix="failed_jobs",
    on_error=_failed_log_error,
)


def _get_skipped_jobs_log_path() -> Path:
    """Get today's log file path for skipped jobs."""
    return _skipped_logger.path_for()


def _get_failed_jobs_log_path() -> Path:
    """Get today's log file path for failed jobs."""
    return _failed_logger.path_for()


def _append_jsonl_batch(path: Path, entries: list[dict[str, Any]]) -> None:
    """Append multiple JSONL records in a single write."""
    target = _failed_logger if path.name.startswith("failed_jobs_") else _skipped_logger
    target.log_many(entries)


def _log_failed_job(
    job_id: UUID,
    error_type: str,
    error_message: str,
    will_retry: bool,
    retry_attempt: int = 0,
    *,
    company: str = "",
    title: str = "",
) -> None:
    """Log a failed job to the daily log file."""
    entry: dict[str, Any] = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "job_id": str(job_id),
        "company": company,
        "title": title,
        "error_type": error_type,
        "error_message": error_message[:500] if error_message else "",
        "will_retry": will_retry,
    }
    if retry_attempt > 0:
        entry["retry_attempt"] = retry_attempt
    _failed_logger.log(entry)


def _classify_error(error: BaseException) -> tuple[str, bool]:
    """Classify error as (error_type, is_retryable)."""
    return classify_error(error)


async def _fetch_job_ids_batch(
    db: AsyncSession,
    batch_size: int,
    after_id: UUID | None = None,
    excluded_ids: set[UUID] | None = None,
) -> list[UUID]:
    """Fetch a batch of job IDs without embeddings or permanent skip markers."""
    cleaned_text = embedding_candidate_text_sql()
    stmt = (
        select(Job.id)
        .where(Job.is_active.is_(True))
        .where(Job.description_embedding.is_(None))
        .where(Job.embedding_skip_reason.is_(None))
        .where(_embedding_recency_filter())
        .where(func.length(cleaned_text) >= MIN_EMBEDDABLE_TEXT_LENGTH)
        .order_by(Job.id)
        .limit(batch_size)
    )
    if excluded_ids:
        stmt = stmt.where(Job.id.notin_(excluded_ids))
    if after_id is not None:
        stmt = stmt.where(Job.id > after_id)

    result = await db.execute(stmt)
    job_ids = result.scalars().all()
    return list(job_ids)


async def _fetch_jobs_by_ids(db: AsyncSession, job_ids: list[UUID]) -> list[Job]:
    """Load only the fields used by embedding batches and retry logging."""
    if not job_ids:
        return []
    result = await db.execute(
        select(Job)
        .where(Job.id.in_(job_ids))
        .options(
            load_only(
                Job.id,
                Job.title,
                Job.company,
                Job.description_text,
                Job.embedding_input_hash,
                raiseload=True,
            ),
        )
    )
    jobs = result.scalars().all()
    return list(jobs)


def _pending_embedding_filters() -> tuple[Any, ...]:
    """Jobs still waiting for an embedding, before the text-length check."""
    return (
        Job.is_active.is_(True),
        Job.description_embedding.is_(None),
        Job.embedding_skip_reason.is_(None),
        _embedding_recency_filter(),
    )


async def _get_remaining_count(db: AsyncSession) -> int:
    """Exact count of jobs without embeddings.

    Runs the regex text cleanup over every pending job's description: about
    3 minutes on production with ~434k pending (Dec 2026). Use it once per
    run at most; progress lines use ``_get_pending_count_estimate`` and
    arithmetic instead.
    """
    cleaned_text = embedding_candidate_text_sql()
    result = await db.execute(
        select(func.count())
        .select_from(Job)
        .where(*_pending_embedding_filters())
        .where(func.length(cleaned_text) >= MIN_EMBEDDABLE_TEXT_LENGTH)
    )
    return result.scalar() or 0


async def _get_pending_count_estimate(db: AsyncSession) -> int:
    """Cheap upper bound of ``_get_remaining_count``.

    ``octet_length`` reads the stored size without decompressing or cleaning
    the text, and bytes >= characters >= cleaned characters, so this never
    undercounts: it is 0 whenever the real count is 0. The reverse does not
    hold. Rows whose raw text passes but cleaned text does not (an empty
    ``<div>`` wrapper, short multibyte text) are never fetched, so they stay
    in this count while the real count can be 0. On production
    (Dec 2026) it took 1.6 s and returned 434,052 against the exact ~434k,
    versus ~3 minutes for the exact count.
    """
    result = await db.execute(
        select(func.count())
        .select_from(Job)
        .where(*_pending_embedding_filters())
        .where(func.octet_length(Job.description_text) >= MIN_EMBEDDABLE_TEXT_LENGTH)
    )
    return result.scalar() or 0


async def _process_batch(
    db: AsyncSession,
    jobs: list[Job],
    embedder: EmbeddingService,
    batch_num: int,
    retry_attempt: int = 0,
) -> BatchResult:
    """Process a single batch of jobs with embeddings."""
    if not jobs:
        return BatchResult(0, 0, 0, [])

    jobs_in_db, texts, skipped_jobs = _prepare_job_texts(jobs)
    skipped = len(skipped_jobs)

    if skipped_jobs:
        await _mark_jobs_skipped(db, skipped_jobs)

    if not jobs_in_db:
        await db.commit()
        return BatchResult(0, 0, skipped, [])

    success, errors, failed = await _embed_and_save(db, jobs_in_db, texts, embedder, batch_num, retry_attempt)
    return BatchResult(success, errors, skipped, failed)


def _prepare_job_texts(jobs: list[Job]) -> tuple[list[Job], list[str], list[tuple[UUID, str]]]:
    """Prepare job texts for embedding, filtering invalid ones."""
    jobs_in_db = []
    texts = []
    skipped_jobs: list[tuple[UUID, str]] = []
    skipped_entries: list[dict[str, Any]] = []
    log_path = _get_skipped_jobs_log_path()
    timestamp = datetime.now(timezone.utc).isoformat()

    for job in jobs:
        desc_raw = getattr(job, "description_text", None)
        desc_str = str(desc_raw) if desc_raw is not None else ""
        text = clean_text_for_embedding(desc_str)
        text_length = len(text)

        if not text:
            skipped_jobs.append((job.id, "empty_text"))
            skipped_entries.append(
                {
                    "timestamp": timestamp,
                    "job_id": str(job.id),
                    "company": job.company,
                    "title": job.title,
                    "reason": "empty_text",
                    "text_length": text_length,
                }
            )
            if len(skipped_entries) >= LOG_FLUSH_BATCH_SIZE:
                _append_jsonl_batch(log_path, skipped_entries)
                skipped_entries.clear()
            continue
        if text_length < MIN_EMBEDDABLE_TEXT_LENGTH:
            skipped_jobs.append((job.id, "too_short"))
            skipped_entries.append(
                {
                    "timestamp": timestamp,
                    "job_id": str(job.id),
                    "company": job.company,
                    "title": job.title,
                    "reason": "too_short",
                    "text_length": text_length,
                }
            )
            if len(skipped_entries) >= LOG_FLUSH_BATCH_SIZE:
                _append_jsonl_batch(log_path, skipped_entries)
                skipped_entries.clear()
            continue

        jobs_in_db.append(job)
        # The length checks above use the description alone, matching the SQL
        # candidate filter: a title must not make an empty posting embeddable.
        texts.append(clean_text_for_embedding(job_embedding_text(job.title, desc_str)))

    if skipped_entries:
        _append_jsonl_batch(log_path, skipped_entries)

    return jobs_in_db, texts, skipped_jobs


async def _mark_jobs_skipped(db: AsyncSession, skipped_jobs: list[tuple[UUID, str]]) -> None:
    """Persist permanent embedding skip markers so unembeddable jobs do not loop forever."""
    if not skipped_jobs:
        return

    skipped_at = datetime.now(timezone.utc)
    batch = values(
        column("id", PG_UUID(as_uuid=True)),
        column("reason", String),
        name="v",
    ).data(sorted(skipped_jobs, key=lambda item: str(item[0])))

    await db.execute(
        update(Job)
        .where(Job.id == batch.c.id)
        .values(
            embedding_skip_reason=cast(batch.c.reason, String),
            embedding_skipped_at=skipped_at,
        )
        .execution_options(synchronize_session=False)
    )


def _embedding_update_stmt(rows: list[tuple[UUID, list[float], str, str | None]]):
    """Build one multi-row UPDATE for a batch of freshly computed embeddings.

    Replaces one `UPDATE ... WHERE jobs.id = $1` round trip per job (197,649 of
    them in the last measured window) with a single `UPDATE ... FROM (VALUES ...)`.
    Postgres still writes one row version per row, so this does not by itself
    reduce WAL or physical writes -- it removes the per-row round trip, parse,
    plan, and ORM overhead. The write-volume reductions come from dropping the
    HNSW index and shrinking the embedding column.

    Every guard from the per-row form is preserved, so a row is still only
    written when it is active, unembedded, unskipped, and its text has not
    changed since it was read. `rowcount` therefore keeps its original meaning:
    the number of jobs actually embedded.

    Each row carries (id, embedding, hash of the text embedded, stored hash as
    read). "Unchanged since read" compares the stored hash with the one read,
    not with the new hash: when the hash definition changes (as when the title
    joined the embedded text), a row still holding an old-style hash would
    otherwise never match and be re-embedded and discarded on every run.

    The embedding column type is read from the model rather than hardcoded so
    this keeps working when the column changes dimension or precision. The
    explicit CAST matters: inside a multi-row VALUES the parameters resolve to
    `unknown`/`text`, which has no implicit coercion to `vector`.
    """
    embedding_type = Job.__table__.c.description_embedding.type
    # Id order, so this UPDATE locks rows in the same order as the classify
    # update. (The ingest upsert locks in board order; reconcile_board retries.)
    rows = sorted(rows, key=lambda row: str(row[0]))
    batch = values(
        column("id", PG_UUID(as_uuid=True)),
        column("emb", embedding_type),
        column("hash", String),
        column("read_hash", String),
        name="v",
    ).data(rows)

    return (
        update(Job)
        .where(Job.id == batch.c.id)
        .where(Job.is_active.is_(True))
        .where(Job.description_embedding.is_(None))
        .where(Job.embedding_skip_reason.is_(None))
        .where(
            or_(
                Job.embedding_input_hash == batch.c.hash,
                Job.embedding_input_hash.is_not_distinct_from(batch.c.read_hash),
            )
        )
        .values(
            description_embedding=cast(batch.c.emb, embedding_type),
            embedding_input_hash=cast(batch.c.hash, String),
            embedding_skip_reason=None,
            embedding_skipped_at=None,
        )
        .execution_options(synchronize_session=False)
    )


SKIP_REASON_PERMANENT_ERROR = "embedding_permanent_error"


async def _embed_sub_batch(
    embedder: EmbeddingService,
    batch_jobs: list[Job],
    batch_texts: list[str],
    api_batch_size: int,
) -> tuple[list[tuple[Job, list[float]]], list[tuple[Job, BaseException]]]:
    """Embed one API sub-batch, isolating permanently failing items.

    A permanent (non-retryable) failure of a multi-item request says nothing
    about which item caused it, so each item is retried on its own; only the
    items that still fail permanently are reported as failures. Retryable
    failures are reported for the whole sub-batch and left to the retry queue.

    A rejected API key (``EmbeddingAuthError``) is raised, never reported per
    job: it is a configuration error, and recording it would mark healthy jobs
    ``embedding_permanent_error`` or fill the failed-jobs log with every job.
    """
    try:
        embeddings = await embedder.embed_many(batch_texts, batch_size=api_batch_size)
        return list(zip(batch_jobs, embeddings)), []
    except (asyncio.CancelledError, EmbeddingAuthError):
        raise
    except Exception as e:  # noqa: BLE001  # any embedding failure is classified and recorded per job
        _, is_retryable = _classify_error(e)
        if is_retryable or len(batch_jobs) == 1:
            return [], [(job, e) for job in batch_jobs]
        logger.warning(
            "  Sub-batch of %d failed permanently (%s); retrying items individually",
            len(batch_jobs),
            e,
        )

    embedded: list[tuple[Job, list[float]]] = []
    failures: list[tuple[Job, BaseException]] = []
    for job, text in zip(batch_jobs, batch_texts):
        try:
            item_embeddings = await embedder.embed_many([text], batch_size=1)
            embedded.append((job, item_embeddings[0]))
        except (asyncio.CancelledError, EmbeddingAuthError):
            raise
        except Exception as item_error:  # noqa: BLE001  # classified below like batch failures
            failures.append((job, item_error))
    return embedded, failures


async def _embed_and_save(
    db: AsyncSession,
    jobs: list[Job],
    texts: list[str],
    embedder: EmbeddingService,
    batch_num: int,
    retry_attempt: int,
) -> tuple[int, int, list[tuple[UUID, BaseException]]]:
    """Embed texts and save to database.

    The embedding call and the DB write are separate steps, and each sub-batch
    write runs in a savepoint, so a DB failure is not mistaken for a retryable
    embedding error and only loses that sub-batch instead of poisoning the
    session and the final commit.
    """
    success = 0
    errors = 0
    failed: list[tuple[UUID, BaseException]] = []
    api_batch_size = get_config().embeddings.api_batch_size

    for i in range(0, len(texts), api_batch_size):
        batch_texts = texts[i : i + api_batch_size]
        batch_jobs = jobs[i : i + api_batch_size]

        try:
            embedded, failures = await _embed_sub_batch(embedder, batch_jobs, batch_texts, api_batch_size)
        except asyncio.CancelledError:
            logger.warning(f"  Batch {batch_num} cancelled during embedding")
            raise

        permanent_jobs: list[Job] = []
        for error in {id(err): err for _, err in failures}.values():
            group = [job for job, err in failures if err is error]
            batch_success, batch_errors, batch_failed = _handle_batch_error(group, error, batch_num, retry_attempt)
            success += batch_success
            errors += batch_errors
            failed.extend(batch_failed)
            if batch_errors:
                permanent_jobs.extend(group)

        written = 0
        try:
            async with db.begin_nested():
                if embedded:
                    rows = [
                        (
                            job.id,
                            embedding,
                            embedding_input_hash(job_embedding_text(job.title, job.description_text)),
                            job.embedding_input_hash,
                        )
                        for job, embedding in embedded
                    ]
                    result = await db.execute(_embedding_update_stmt(rows))
                    written = int(getattr(result, "rowcount", 0) or 0)
                # Only mark item-specific failures. If nothing in the sub-batch embedded,
                # the provider itself is failing (bad key, model or URL; 401/403/404 are
                # "permanent" too), and marking would permanently skip healthy jobs.
                if permanent_jobs and embedded:
                    await _mark_jobs_skipped(db, [(job.id, SKIP_REASON_PERMANENT_ERROR) for job in permanent_jobs])
            success += written
        except asyncio.CancelledError:
            raise
        except Exception as db_error:  # noqa: BLE001  # DB write failure loses only this sub-batch
            logger.error(f"  Batch {batch_num} sub-batch DB write failed: {db_error}")
            errors += len(embedded)

    await db.commit()
    db.expunge_all()  # detach Job ORM objects so they can be GC'd immediately

    return success, errors, failed


def _handle_batch_error(
    batch_jobs: list[Job],
    error: BaseException,
    batch_num: int,
    retry_attempt: int,
) -> tuple[int, int, list[tuple[UUID, BaseException]]]:
    """Handle an error during batch embedding."""
    error_type, is_retryable = _classify_error(error)
    failed: list[tuple[UUID, BaseException]] = []

    if is_retryable:
        for job in batch_jobs:
            failed.append((job.id, error))
        logger.warning(f"  Batch {batch_num} sub-batch error (retryable): {error_type} - {error}")
        return 0, 0, failed

    for job in batch_jobs:
        _log_failed_job(
            job.id,
            error_type,
            str(error),
            will_retry=False,
            retry_attempt=retry_attempt,
            company=job.company,
            title=job.title,
        )
    logger.warning(f"  Batch {batch_num} sub-batch error (permanent): {error_type} - {error}")
    return 0, len(batch_jobs), failed


async def _process_with_semaphore(
    semaphore: asyncio.Semaphore,
    job_ids: list[UUID],
    embedder: EmbeddingService,
    batch_num: int,
    retry_attempt: int = 0,
) -> BatchResult:
    """Process a batch with semaphore-controlled concurrency."""
    import gc

    async with semaphore:
        async with AsyncSessionLocal() as db:
            jobs = await _fetch_jobs_by_ids(db, job_ids)
            result = await _process_batch(db, jobs, embedder, batch_num, retry_attempt=retry_attempt)
            success, errors, skipped, _ = result
            logger.info(
                f"  Batch {batch_num}: {success} success, {errors} errors, {skipped} skipped"
                + (f" (retry {retry_attempt})" if retry_attempt > 0 else "")
            )

            # Bound retained ORM/native memory during large runs.
            if batch_num % 50 == 0:
                gc.collect()

            return result
