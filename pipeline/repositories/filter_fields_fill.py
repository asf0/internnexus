"""Fill ``jobs.job_type`` and ``jobs.work_mode`` from the title and location.

Rows written by ingest already carry these values (see
``pipeline.domain.filter_fields``); this catches the ones stored before that.
"""

from __future__ import annotations

import logging
from datetime import datetime
from functools import partial
from typing import cast
from uuid import UUID

from sqlalchemy import Table, bindparam, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from pipeline.domain.filter_fields import job_type_from_title, work_mode_from_text
from pipeline.infra.job_cache import invalidate_job_detail_cache
from pipeline.infra.models import Job, JobSource
from pipeline.repositories.db_retry import with_db_retry

logger = logging.getLogger(__name__)

# Rows examined per transaction. Both columns are in an index, so a filled row
# writes to every index of the table, the embedding (HNSW) and search (GIN) ones
# included. Small transactions keep row locks short beside ingest and searches.
FILL_BATCH_SIZE = 1000
_PROGRESS_EVERY_BATCHES = 50


async def fill_filter_fields(
    session: AsyncSession, *, since: datetime | None, batch_size: int = FILL_BATCH_SIZE, limit: int | None = None, dry_run: bool = False
) -> int:
    """Fill both columns on active jobs seen since ``since`` (every active job if None).

    Walks the table by id and commits each batch, so an interrupted run keeps
    what it did; running it again only re-reads those rows. ``limit`` caps the
    rows examined. ``dry_run`` only reads. Returns the number of rows updated
    (or that would be).
    """
    last_id: UUID | None = None
    examined = updated = batches = 0
    while limit is None or examined < limit:
        size = batch_size if limit is None else min(batch_size, limit - examined)
        ids, changed_ids = await with_db_retry(
            partial(_fill_batch, session, since=since, after=last_id, size=size, dry_run=dry_run), rollback=session.rollback
        )
        if not ids:
            break
        last_id = ids[-1]
        examined += len(ids)
        updated += len(changed_ids)
        batches += 1
        if changed_ids and not dry_run:
            await invalidate_job_detail_cache(changed_ids)
        if batches % _PROGRESS_EVERY_BATCHES == 0:
            logger.info("Job type and work mode: %d jobs examined, %d to fill so far", examined, updated)
    logger.info(
        "Job type and work mode: %s %d of %d active jobs", "would update" if dry_run else "updated", updated, examined
    )
    return updated


async def _fill_batch(
    session: AsyncSession, *, since: datetime | None, after: UUID | None, size: int, dry_run: bool
) -> tuple[list[UUID], list[UUID]]:
    """Process one page of ids; return (ids read, ids updated or, in a dry run, to update)."""
    stmt = select(Job.id, Job.source, Job.title, Job.location, Job.job_type, Job.work_mode).where(
        Job.is_active.is_(True)
    )
    if since is not None:
        stmt = stmt.where(Job.last_seen >= since)
    if after is not None:
        stmt = stmt.where(Job.id > after)
    rows = (await session.execute(stmt.order_by(Job.id).limit(size))).all()

    updates = []
    for row in rows:
        stored_type = row.job_type.value if row.job_type else None
        stored_mode = row.work_mode.value if row.work_mode else None
        if row.source is JobSource.manual and stored_type is not None:
            job_type = stored_type  # An admin chose it; do not overrule them.
        else:
            job_type = job_type_from_title(row.title, stored_type)
        work_mode = work_mode_from_text(row.title, row.location, stored_mode)
        if (job_type, work_mode) != (stored_type, stored_mode):
            updates.append(
                {
                    "b_id": row.id,
                    "b_title": row.title,
                    "b_location": row.location,
                    "b_old_job_type": stored_type,
                    "b_old_work_mode": stored_mode,
                    "b_job_type": job_type,
                    "b_work_mode": work_mode,
                }
            )

    if updates and not dry_run:
        table = cast(Table, Job.__table__)
        await session.execute(
            update(table)
            .where(
                # Only while the row is still the one read: ingest may be
                # running, and its values are newer.
                table.c.id == bindparam("b_id"),
                table.c.title == bindparam("b_title"),
                table.c.location == bindparam("b_location"),
                table.c.job_type.is_not_distinct_from(bindparam("b_old_job_type", type_=table.c.job_type.type)),
                table.c.work_mode.is_not_distinct_from(bindparam("b_old_work_mode", type_=table.c.work_mode.type)),
            )
            .values(job_type=bindparam("b_job_type"), work_mode=bindparam("b_work_mode")),
            updates,
        )
    await session.commit()
    return [row.id for row in rows], [update_["b_id"] for update_ in updates]
