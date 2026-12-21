"""Job-row preparation and changed-only upsert statement construction.

These builders live in the repository layer so both the ingestion stage and
board-snapshot reconciliation can share them without importing upward.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import case, literal_column, or_
from sqlalchemy.dialects.postgresql import insert

from internnexus_core.text import clean_job_description, embedding_input_hash, job_embedding_text, strip_control_chars
from pipeline.domain.filter_fields import job_type_from_title, work_mode_from_text
from pipeline.domain.job_identity import fingerprint_for
from pipeline.domain.schemas import JobSchema
from pipeline.infra.models import Job, JobSource


def build_job_rows(jobs: list[JobSchema]) -> tuple[list[dict], list[dict]]:
    """Project jobs into job and sighting insert rows."""
    job_rows: list[dict] = []
    sighting_rows: list[dict] = []
    for job in jobs:
        fingerprint = fingerprint_for(job)
        source = JobSource(job.source)
        description_text = clean_job_description(job.description_text) or ""
        title = strip_control_chars(job.title) or ""
        location = strip_control_chars(job.location)
        job_rows.append(
            {
                "fingerprint": fingerprint,
                "source": source,
                "title": title,
                "company": strip_control_chars(job.company) or "",
                "location": location,
                # Set only when the ATS sent a structured location; otherwise
                # None, and cleanup derives them from ``location``.
                "city": strip_control_chars(job.city),
                "state": strip_control_chars(job.state),
                "country": strip_control_chars(job.country),
                "apply_url": strip_control_chars(job.apply_url) or "",
                "description_text": description_text,
                "description_embedding": job.description_embedding,
                "embedding_input_hash": embedding_input_hash(job_embedding_text(title, description_text)),
                "job_category": job.job_category,
                # Derived here as well as in cleanup's fill of older rows.
                # Writing what the source sent would empty those columns again
                # on every change to the posting. The content hash covers only
                # the source's own values, so this does not change it.
                "job_type": job_type_from_title(title, job.job_type),
                "work_mode": work_mode_from_text(title, location or "", job.work_mode),
                "posted_at": job.posted_at,
                "is_active": True,
            }
        )
        sighting_rows.append({"fingerprint": fingerprint, "source": source})
    return job_rows, sighting_rows


# Why a row was written, read from PostgreSQL 18's RETURNING OLD/NEW. For an
# insert OLD is all NULL, so every flag but ``inserted`` is false. The flags
# only cost anything for rows that were written: unchanged rows are filtered
# out by the ON CONFLICT ... WHERE and return nothing.
CHANGE_REASONS: tuple[str, ...] = (
    "inserted",
    "title",
    "company",
    "location",
    "location_fields",
    "description",
    "posted_at",
    "job_type",
    "work_mode",
    "reactivated",
)
_CHANGE_REASON_SQL: dict[str, str] = {
    "inserted": "old.id IS NULL",
    "title": "old.id IS NOT NULL AND old.title IS DISTINCT FROM new.title",
    "company": "old.id IS NOT NULL AND old.company IS DISTINCT FROM new.company",
    "location": "old.id IS NOT NULL AND old.location IS DISTINCT FROM new.location",
    # A structured location from the ATS was written. Rows without one only
    # have their fields cleared by a ``location`` change, already counted
    # there, so require a non-NULL new value to mirror the WHERE clause.
    "location_fields": (
        "old.id IS NOT NULL AND (new.city IS NOT NULL OR new.state IS NOT NULL OR new.country IS NOT NULL)"
        " AND (old.city IS DISTINCT FROM new.city"
        " OR old.state IS DISTINCT FROM new.state OR old.country IS DISTINCT FROM new.country)"
    ),
    # Compare TOAST chunk ids when both values are out of line: an unchanged
    # description keeps its pointer (see the SET below), so this avoids
    # detoasting and comparing ~3 KB per written row. Inline values compare
    # directly.
    "description": (
        "old.id IS NOT NULL AND CASE"
        " WHEN pg_column_toast_chunk_id(old.description_text) IS NOT NULL"
        " AND pg_column_toast_chunk_id(new.description_text) IS NOT NULL"
        " THEN pg_column_toast_chunk_id(old.description_text) <> pg_column_toast_chunk_id(new.description_text)"
        " ELSE old.description_text IS DISTINCT FROM new.description_text END"
    ),
    "posted_at": "old.id IS NOT NULL AND old.posted_at IS DISTINCT FROM new.posted_at",
    "job_type": "old.id IS NOT NULL AND old.job_type IS DISTINCT FROM new.job_type",
    "work_mode": "old.id IS NOT NULL AND old.work_mode IS DISTINCT FROM new.work_mode",
    "reactivated": "old.id IS NOT NULL AND old.is_active IS NOT TRUE AND new.is_active IS TRUE",
}


def count_change_reasons(rows: Iterable[Sequence[Any]]) -> Counter[str]:
    """Tally the per-reason flags returned by :func:`changed_only_job_upsert`.

    Rows shorter than the full RETURNING list (test doubles that return only
    the id) contribute nothing.
    """
    counts: Counter[str] = Counter()
    for row in rows:
        if len(row) < 1 + len(CHANGE_REASONS):
            continue
        for reason, flag in zip(CHANGE_REASONS, row[1 : 1 + len(CHANGE_REASONS)], strict=True):
            if flag:
                counts[reason] += 1
    return counts


def changed_only_job_upsert(rows: list[dict]):
    """Build the insert-on-conflict statement that only writes changed rows."""
    stmt = insert(Job).values(rows)
    excluded = stmt.excluded

    title_changed = Job.title.is_distinct_from(excluded.title)
    company_changed = Job.company.is_distinct_from(excluded.company)
    location_changed = Job.location.is_distinct_from(excluded.location)
    description_changed = Job.description_text.is_distinct_from(excluded.description_text)
    posted_at_changed = Job.posted_at.is_distinct_from(excluded.posted_at)
    job_type_changed = Job.job_type.is_distinct_from(excluded.job_type)
    work_mode_changed = Job.work_mode.is_distinct_from(excluded.work_mode)
    # A job an admin took down stays down, however often it is listed again.
    not_hidden = Job.admin_hidden_at.is_(None)
    reactivated = Job.is_active.is_not(True) & not_hidden
    # The ATS sent a structured location: it is authoritative and replaces
    # whatever cleanup derived. Without one, cleanup's values are kept unless
    # the free-text location changed, which clears them for re-parsing.
    has_source_location = or_(
        excluded.city.is_not(None), excluded.state.is_not(None), excluded.country.is_not(None)
    )
    source_location_changed = has_source_location & or_(
        Job.city.is_distinct_from(excluded.city),
        Job.state.is_distinct_from(excluded.state),
        Job.country.is_distinct_from(excluded.country),
    )
    classification_input_changed = or_(title_changed, description_changed)
    # Legacy rows have no hash. Until they are touched by a material source
    # update, compare the embedded fields directly as a conservative fallback.
    embedding_input_changed = or_(
        Job.embedding_input_hash.is_not(None)
        & Job.embedding_input_hash.is_distinct_from(excluded.embedding_input_hash),
        Job.embedding_input_hash.is_(None) & classification_input_changed,
    )
    # empty_text and too_short are judged on the description alone, so a
    # title-only change keeps them. embedding_permanent_error (the provider
    # rejected the embedded text, which includes the title) is cleared on any
    # embedded-text change. Literal mirrors stages.embeddings.batch_embedder.
    skip_marker_stale = or_(
        description_changed,
        embedding_input_changed & (Job.embedding_skip_reason == "embedding_permanent_error"),
    )

    return stmt.on_conflict_do_update(
        index_elements=[Job.fingerprint],
        set_={
            "title": excluded.title,
            "company": excluded.company,
            "location": excluded.location,
            "city": case((has_source_location, excluded.city), (location_changed, None), else_=Job.city),
            "state": case((has_source_location, excluded.state), (location_changed, None), else_=Job.state),
            "country": case((has_source_location, excluded.country), (location_changed, None), else_=Job.country),
            # Keep the stored value when the text is unchanged. Assigning
            # excluded.description_text writes a fresh out-of-line TOAST copy
            # of an identical ~3 KB value on every row written for any other
            # reason (posted_at, location, reactivation), which is what bloated
            # the jobs TOAST table. Re-assigning the old datum keeps its pointer.
            "description_text": case(
                (description_changed, excluded.description_text),
                else_=Job.description_text,
            ),
            # The hash describes the text behind the stored vector. Relabel it only
            # when that vector is reset or absent; otherwise a description-only
            # vector would be stamped with a title+description hash and never redone.
            "embedding_input_hash": case(
                (or_(embedding_input_changed, Job.description_embedding.is_(None)), excluded.embedding_input_hash),
                else_=Job.embedding_input_hash,
            ),
            "description_embedding": case(
                (embedding_input_changed, None),
                else_=Job.description_embedding,
            ),
            "embedding_skip_reason": case(
                (skip_marker_stale, None),
                else_=Job.embedding_skip_reason,
            ),
            "embedding_skipped_at": case(
                (skip_marker_stale, None),
                else_=Job.embedding_skipped_at,
            ),
            "job_category": case(
                (classification_input_changed, None),
                else_=Job.job_category,
            ),
            "classification_failures": case(
                (classification_input_changed, 0),
                else_=Job.classification_failures,
            ),
            "job_type": excluded.job_type,
            "work_mode": excluded.work_mode,
            "posted_at": excluded.posted_at,
            "last_seen": datetime.now(timezone.utc),
            "is_active": not_hidden,
        },
        where=or_(
            title_changed,
            company_changed,
            location_changed,
            source_location_changed,
            description_changed,
            posted_at_changed,
            job_type_changed,
            work_mode_changed,
            reactivated,
        ),
    ).returning(
        Job.id,
        *(literal_column(_CHANGE_REASON_SQL[reason]).label(f"changed_{reason}") for reason in CHANGE_REASONS),
    )
