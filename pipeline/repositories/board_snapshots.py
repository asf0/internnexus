"""Persistence and atomic reconciliation for canonical ATS board snapshots."""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, exists, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from pipeline.domain.board_snapshot import BoardSnapshot, canonical_json
from pipeline.repositories.db_retry import with_db_retry
from pipeline.repositories.job_upsert import build_job_rows, changed_only_job_upsert, count_change_reasons
from pipeline.repositories.job_text_sql import rowcount as _rowcount
from pipeline.infra.models import Job, JobBoardMembership, JobBoardSnapshot, JobSource, PipelineSyncState
from pipeline.infra.job_cache import invalidate_job_detail_cache
from pipeline.infra.pipeline_config import get_config

SYNC_STATE_ID = 1

# A fingerprint missing from the latest fetch is kept as a *pending* member
# instead of being deactivated immediately, so a single scrape gap doesn't read
# as a closure. Deactivation only happens once it is *still* missing on the
# next reconcile, i.e. it's already pending.
#
# In memory a board's membership is a manifest, ``{fingerprint: content_hash}``,
# with this prefix (never a valid hex sha256 digest) on a pending entry's hash.
# ``board_hash`` is the digest of that canonical map, exactly as when it was
# stored as JSONB, so existing hashes stay valid. In the database it is one
# ``job_board_memberships`` row per entry with ``pending`` as a boolean.
_PENDING_PREFIX = "pending:"

# A preserved (suspicious or partial) fetch carries the entries missing from it
# instead of striking them. The number of consecutive carries is kept in the
# entry's hash as ``c<N>:<hash>`` (after any ``pending:``), which needs no
# schema change. An entry carried ``MAX_CARRIES`` times is treated as normally
# missing (strike, then deactivation), so a posting that is really gone cannot
# stay active, and a board cannot grow its manifest, forever. The counter is
# dropped when the posting is listed again (its plain hash then differs).
MAX_CARRIES = 3
_CARRY_RE = re.compile(r"c(\d+):")


def _split_entry(value: str) -> tuple[str, int, str]:
    """Return ``(pending prefix or "", carries so far, bare hash)`` of a manifest value."""
    prefix = _PENDING_PREFIX if value.startswith(_PENDING_PREFIX) else ""
    rest = value[len(prefix) :]
    match = _CARRY_RE.match(rest)
    return (prefix, int(match.group(1)), rest[match.end() :]) if match else (prefix, 0, rest)

# Rows per membership INSERT/DELETE: 5 bind parameters each, far below
# PostgreSQL's 32767-parameter limit.
_MEMBERSHIP_BATCH = 2000

# An unchanged board's verification timestamp is refreshed at most this often,
# so the zero-write unchanged path stays zero-write for repeated runs within a
# day. Far below any sensible ``sync.board_stale_days``, and below the earliest
# a settled board can be due (half of a 2-day refresh interval), so fetching a
# due board always resets its age.
VERIFY_REFRESH_INTERVAL = timedelta(hours=20)


@dataclass(frozen=True, slots=True)
class BoardReconcileStats:
    changed: int = 0
    deactivated: int = 0
    snapshot_changed: bool = False
    change_reasons: Counter[str] = field(default_factory=Counter)
    # False when the persisted manifest carries pending or carried entries.
    settled: bool = True


def _snapshot_upsert(
    source: JobSource,
    company_slug: str,
    snapshot: BoardSnapshot,
    *,
    verified: bool = True,
):
    """Insert or replace a board snapshot.

    ``verified`` refreshes ``last_verified_at``. An unverified write (a
    confirmed-404 board being drained) keeps the old timestamp so the board
    still ages towards retirement; a brand-new row always starts verified.
    """
    now = datetime.now(timezone.utc)
    statement = insert(JobBoardSnapshot).values(
        source=source,
        company_slug=company_slug,
        board_hash=snapshot.board_hash,
        # Rollback compatibility only; see JobBoardSnapshot.manifest.
        manifest=snapshot.manifest,
        job_count=snapshot.job_count,
        changed_at=now,
        last_verified_at=now,
    )
    set_ = {
        "board_hash": statement.excluded.board_hash,
        "manifest": statement.excluded.manifest,
        "job_count": statement.excluded.job_count,
        "changed_at": statement.excluded.changed_at,
    }
    if verified:
        set_["last_verified_at"] = statement.excluded.last_verified_at
    return statement.on_conflict_do_update(
        index_elements=[
            JobBoardSnapshot.source,
            JobBoardSnapshot.company_slug,
        ],
        set_=set_,
    )


def _needs_verify_refresh(current: JobBoardSnapshot, now: datetime) -> bool:
    last = getattr(current, "last_verified_at", None)
    return last is None or now - last >= VERIFY_REFRESH_INTERVAL


async def _refresh_verified(session: AsyncSession, source: JobSource, company_slug: str, now: datetime) -> None:
    """Narrow single-column UPDATE of an unchanged board's verification time."""
    try:
        await session.execute(
            update(JobBoardSnapshot)
            .where(
                JobBoardSnapshot.source == source,
                JobBoardSnapshot.company_slug == company_slug,
            )
            .values(last_verified_at=now)
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise


async def is_bootstrap_complete(session: AsyncSession) -> bool:
    result = await session.execute(
        select(PipelineSyncState.snapshots_bootstrapped).where(PipelineSyncState.id == SYNC_STATE_ID)
    )
    return bool(result.scalar_one_or_none())


async def mark_bootstrap_complete(session: AsyncSession) -> None:
    """Durably mark the one-time snapshot bootstrap as complete."""
    now = datetime.now(timezone.utc)
    statement = insert(PipelineSyncState).values(
        id=SYNC_STATE_ID,
        snapshots_bootstrapped=True,
        snapshots_bootstrapped_at=now,
    )
    statement = statement.on_conflict_do_update(
        index_elements=[PipelineSyncState.id],
        set_={
            "snapshots_bootstrapped": True,
            "snapshots_bootstrapped_at": now,
        },
    )
    try:
        await session.execute(statement)
        await session.commit()
    except Exception:
        await session.rollback()
        raise


async def load_snapshot(
    session: AsyncSession,
    source: JobSource | str,
    company_slug: str,
    *,
    for_update: bool = False,
) -> JobBoardSnapshot | None:
    statement = select(JobBoardSnapshot).where(
        JobBoardSnapshot.source == JobSource(source),
        JobBoardSnapshot.company_slug == company_slug,
    )
    if for_update:
        statement = statement.with_for_update()
    result = await session.execute(statement)
    return result.scalar_one_or_none()


def _board_members(source: JobSource, company_slug: str):
    return (JobBoardMembership.source == source) & (JobBoardMembership.company_slug == company_slug)


async def load_manifest(session: AsyncSession, source: JobSource | str, company_slug: str) -> dict[str, str]:
    """Return the board's stored membership as a manifest (see `_PENDING_PREFIX`)."""
    result = await session.execute(
        select(
            JobBoardMembership.fingerprint,
            JobBoardMembership.content_hash,
            JobBoardMembership.pending,
        ).where(_board_members(JobSource(source), company_slug))
    )
    return {
        fingerprint: (_PENDING_PREFIX + content_hash) if pending else content_hash
        for fingerprint, content_hash, pending in result.all()
    }


def _settled_members(source: JobSource):
    """Members listed by their board's last fetch: neither pending nor carried.

    Only these can be kept as they are without being fetched (see
    ``ListedJobs``): a pending or carried entry's stored hash differs from the
    plain hash a fetch would produce, so keeping it would be read as a change.
    """
    return (
        (JobBoardMembership.source == source)
        & JobBoardMembership.pending.is_(False)
        & ~JobBoardMembership.content_hash.regexp_match("^" + _CARRY_RE.pattern)
    )


async def iter_settled_member_jobs(
    session: AsyncSession, source: JobSource | str
) -> AsyncIterator[tuple[str, str, datetime | None, str]]:
    """Stream ``(company_slug, apply_url, posted_at, title)`` of every settled member of a source."""
    normalized_source = JobSource(source)
    statement = (
        select(JobBoardMembership.company_slug, Job.apply_url, Job.posted_at, Job.title)
        .join(Job, Job.fingerprint == JobBoardMembership.fingerprint)
        .where(_settled_members(normalized_source))
        .execution_options(yield_per=10_000)
    )
    result = await session.stream(statement)
    try:
        async for company_slug, apply_url, posted_at, title in result:
            yield company_slug, apply_url, posted_at, title
    finally:
        await result.close()


async def load_settled_board_hashes(
    session: AsyncSession,
    sources: Sequence[JobSource | str],
) -> dict[tuple[str, str], str]:
    """Return ``(source, company_slug) -> board_hash`` for settled boards.

    Excludes any board that currently holds a pending (first-strike) or carried
    membership so two-strike reconciliation is never bypassed by response caching.
    """
    normalized_sources = [JobSource(s) for s in sources]
    if not normalized_sources:
        return {}
    unsettled = exists(
        select(JobBoardMembership.fingerprint).where(
            JobBoardMembership.source == JobBoardSnapshot.source,
            JobBoardMembership.company_slug == JobBoardSnapshot.company_slug,
            (JobBoardMembership.pending.is_(True)) | (JobBoardMembership.content_hash.like("c%:%")),
        )
    )
    result = await session.execute(
        select(JobBoardSnapshot.source, JobBoardSnapshot.company_slug, JobBoardSnapshot.board_hash).where(
            JobBoardSnapshot.source.in_(normalized_sources),
            ~unsettled,
        )
    )
    return {
        (source.value if isinstance(source, JobSource) else str(source), slug): board_hash
        for source, slug, board_hash in result.all()
    }


async def load_settled_empty_boards(
    session: AsyncSession,
    sources: Sequence[JobSource | str],
) -> dict[tuple[str, str], datetime | None]:
    """Return ``(source, company_slug) -> last_verified_at`` for settled empty boards.

    Only boards with ``job_count == 0`` and zero ``job_board_memberships`` rows
    (neither active, pending, nor carried) qualify, so skipping their HTTP fetch
    can never delay a job deactivation.
    """
    normalized_sources = [JobSource(s) for s in sources]
    if not normalized_sources:
        return {}
    has_members = exists(
        select(JobBoardMembership.fingerprint).where(
            JobBoardMembership.source == JobBoardSnapshot.source,
            JobBoardMembership.company_slug == JobBoardSnapshot.company_slug,
        )
    )
    result = await session.execute(
        select(JobBoardSnapshot.source, JobBoardSnapshot.company_slug, JobBoardSnapshot.last_verified_at).where(
            JobBoardSnapshot.source.in_(normalized_sources),
            JobBoardSnapshot.job_count == 0,
            ~has_members,
        )
    )
    return {
        (source.value if isinstance(source, JobSource) else str(source), slug): last_verified_at
        for source, slug, last_verified_at in result.all()
    }


async def load_settled_dormant_boards(
    session: AsyncSession,
    sources: Sequence[JobSource | str],
    *,
    active_window_days: int = 1,
) -> dict[tuple[str, str], tuple[int, datetime | None]]:
    """Return ``(source, company_slug) -> (job_count, last_verified_at)`` for settled dormant boards.

    Selects non-empty boards (``job_count > 0``) with no pending or carried
    memberships whose snapshot has not changed within ``active_window_days``, so
    recently active boards are still fetched on every run while dormant boards
    on heavily rate-limited providers can rotate on a multi-day cadence.
    """
    normalized_sources = [JobSource(s) for s in sources]
    if not normalized_sources:
        return {}
    unsettled = exists(
        select(JobBoardMembership.fingerprint).where(
            JobBoardMembership.source == JobBoardSnapshot.source,
            JobBoardMembership.company_slug == JobBoardSnapshot.company_slug,
            (JobBoardMembership.pending.is_(True)) | (JobBoardMembership.content_hash.like("c%:%")),
        )
    )
    filters = [
        JobBoardSnapshot.source.in_(normalized_sources),
        JobBoardSnapshot.job_count > 0,
        ~unsettled,
    ]
    if active_window_days > 0:
        cutoff = datetime.now(timezone.utc) - timedelta(days=active_window_days)
        filters.append(JobBoardSnapshot.changed_at < cutoff)
    result = await session.execute(
        select(
            JobBoardSnapshot.source,
            JobBoardSnapshot.company_slug,
            JobBoardSnapshot.job_count,
            JobBoardSnapshot.last_verified_at,
        ).where(*filters)
    )
    return {
        (source.value if isinstance(source, JobSource) else str(source), slug): (int(job_count), last_verified_at)
        for source, slug, job_count, last_verified_at in result.all()
    }


async def reconcile_unchanged_board(
    session: AsyncSession,
    source: JobSource | str,
    company_slug: str,
    expected_board_hash: str,
) -> tuple[bool, int]:
    """Verify an HTTP 304 / raw-body-unchanged board against its DB snapshot.

    Returns ``(matched, job_count)``. Refreshes ``last_verified_at`` when due
    without touching ``jobs`` or ``job_board_memberships``.
    """
    normalized_source = JobSource(source)
    current = await load_snapshot(session, normalized_source, company_slug)
    if current is None or current.board_hash != expected_board_hash:
        return False, 0
    # Read before _refresh_verified() commits and expires ORM attributes on AsyncSession.
    job_count = current.job_count
    now = datetime.now(timezone.utc)
    if _needs_verify_refresh(current, now):
        await _refresh_verified(session, normalized_source, company_slug, now)
    return True, job_count


async def load_settled_board_entries(
    session: AsyncSession, source: JobSource | str, company_slug: str
) -> list[tuple[str, str, str]]:
    """Return ``(fingerprint, content_hash, apply_url)`` of a board's settled members."""
    normalized_source = JobSource(source)
    result = await session.execute(
        select(JobBoardMembership.fingerprint, JobBoardMembership.content_hash, Job.apply_url)
        .join(Job, Job.fingerprint == JobBoardMembership.fingerprint)
        .where(_settled_members(normalized_source), JobBoardMembership.company_slug == company_slug)
    )
    return [(fingerprint, content_hash, apply_url) for fingerprint, content_hash, apply_url in result.all()]


async def _write_memberships(
    session: AsyncSession,
    source: JobSource,
    company_slug: str,
    old_manifest: dict[str, str],
    new_manifest: dict[str, str],
) -> None:
    """Write only the membership rows that differ between two manifests.

    The board's snapshot row must already exist (foreign key). Runs inside the
    caller's transaction; the caller commits.
    """
    removed = sorted(old_manifest.keys() - new_manifest.keys())
    for start in range(0, len(removed), _MEMBERSHIP_BATCH):
        await session.execute(
            delete(JobBoardMembership).where(
                _board_members(source, company_slug),
                JobBoardMembership.fingerprint.in_(removed[start : start + _MEMBERSHIP_BATCH]),
            )
        )

    rows = []
    for fingerprint, value in new_manifest.items():
        if old_manifest.get(fingerprint) == value:
            continue
        pending = value.startswith(_PENDING_PREFIX)
        rows.append(
            {
                "source": source,
                "company_slug": company_slug,
                "fingerprint": fingerprint,
                "content_hash": value[len(_PENDING_PREFIX) :] if pending else value,
                "pending": pending,
            }
        )
    for start in range(0, len(rows), _MEMBERSHIP_BATCH):
        statement = insert(JobBoardMembership).values(rows[start : start + _MEMBERSHIP_BATCH])
        await session.execute(
            statement.on_conflict_do_update(
                index_elements=[
                    JobBoardMembership.source,
                    JobBoardMembership.company_slug,
                    JobBoardMembership.fingerprint,
                ],
                set_={
                    "content_hash": statement.excluded.content_hash,
                    "pending": statement.excluded.pending,
                },
            )
        )


async def persist_bootstrap_snapshot(
    session: AsyncSession,
    source: JobSource | str,
    company_slug: str,
    snapshot: BoardSnapshot,
    *,
    verified: bool = True,
) -> None:
    """Persist one resumable bootstrap snapshot without reconciling jobs."""
    normalized_source = JobSource(source)
    try:
        old_manifest = await load_manifest(session, normalized_source, company_slug)
        await session.execute(_snapshot_upsert(normalized_source, company_slug, snapshot, verified=verified))
        await _write_memberships(session, normalized_source, company_slug, old_manifest, snapshot.manifest)
        await session.commit()
    except Exception:
        await session.rollback()
        raise


def _not_present_on_another_board(
    source: JobSource,
    company_slug: str,
):
    return ~exists(
        select(JobBoardMembership.fingerprint).where(
            JobBoardMembership.fingerprint == Job.fingerprint,
            ~_board_members(source, company_slug),
        )
    )


async def reconcile_board(
    session: AsyncSession,
    source: JobSource | str,
    company_slug: str,
    snapshot: BoardSnapshot,
    *,
    batch_size: int | None = None,
    verified: bool = True,
    preserve_missing: bool = False,
    carry_limit: int | None = None,
) -> BoardReconcileStats:
    """Reconcile one board, retrying the whole transaction on a deadlock.

    Overlapped AI writes lock job rows too, so a deadlock with them is possible
    (and Postgres aborts one side). The transaction is safe to replay: every
    attempt starts with a rollback and re-reads the stored snapshot, and the
    only side effect outside the database (cache invalidation) happens after
    the commit. See :func:`_reconcile_board_once` for the semantics.
    """
    return await with_db_retry(
        lambda: _reconcile_board_once(
            session,
            source,
            company_slug,
            snapshot,
            batch_size=batch_size,
            verified=verified,
            preserve_missing=preserve_missing,
            carry_limit=carry_limit,
        ),
        rollback=session.rollback,
    )


async def _reconcile_board_once(
    session: AsyncSession,
    source: JobSource | str,
    company_slug: str,
    snapshot: BoardSnapshot,
    *,
    batch_size: int | None = None,
    verified: bool = True,
    preserve_missing: bool = False,
    carry_limit: int | None = None,
) -> BoardReconcileStats:
    """Atomically reconcile one successfully fetched board without sightings.

    An unchanged hash returns after the locking read, creating no writes and no
    commit. Changed boards batch statements for bounded parameter sizes while
    retaining a single transaction and commit. A fingerprint missing from this
    fetch is deactivated only once it's been missing for two consecutive
    reconciles (see `_PENDING_PREFIX`), so a single scrape gap doesn't read as
    a closure.

    ``preserve_missing`` keeps a fetch from deactivating anything: new and
    changed postings are still upserted and every missing fingerprint is carried
    into the persisted manifest. With ``carry_limit=None`` (a suspicious fetch:
    a mass drop or an empty board) entries are carried exactly as they were,
    uncounted and forever, and still count towards ``job_count``, so the next
    identical fetch is suspicious again; pair it with ``verified=False``. With
    a ``carry_limit`` (a partial fetch: some detail requests failed) the number
    of consecutive carries is counted per entry and, once an entry has been
    carried ``carry_limit`` times, it follows the normal two-strike rule; carried
    entries then do not count towards ``job_count``.
    """
    normalized_source = JobSource(source)
    # The outer job-sync advisory lock serializes reconcilers. Avoid
    # SELECT FOR UPDATE here: tuple locks can dirty heap pages and emit WAL,
    # which would defeat the zero-write unchanged-board path.
    current = await load_snapshot(session, normalized_source, company_slug)
    if current is not None and current.board_hash == snapshot.board_hash:
        now = datetime.now(timezone.utc)
        if verified and _needs_verify_refresh(current, now):
            await _refresh_verified(session, normalized_source, company_slug, now)
        return BoardReconcileStats()

    if batch_size is None:
        batch_size = get_config().ingest.upsert_batch_size
    batch_size = max(1, batch_size)

    old_manifest = await load_manifest(session, normalized_source, company_slug) if current is not None else {}
    changed_fingerprints = [
        fingerprint
        for fingerprint, content_hash in snapshot.manifest.items()
        if old_manifest.get(fingerprint) != content_hash
    ]
    missing_fingerprints = old_manifest.keys() - snapshot.manifest.keys()
    # Preserved fetch: entries not yet carried MAX_CARRIES times are carried
    # as they are (no strike, no deactivation); the rest follow the normal rule.
    counted = preserve_missing and carry_limit is not None
    if not preserve_missing:
        carried: set[str] = set()
    elif carry_limit is None:
        carried = set(missing_fingerprints)
    else:
        carried = {fp for fp in missing_fingerprints if _split_entry(old_manifest[fp])[1] < carry_limit}
    expiring = missing_fingerprints - carried

    # First miss: carry the fingerprint forward into the persisted manifest
    # (tagged pending) instead of deactivating. Second consecutive miss: it's
    # already tagged, so it's genuinely gone.
    already_pending = {
        fingerprint for fingerprint in expiring if old_manifest[fingerprint].startswith(_PENDING_PREFIX)
    }
    newly_missing = expiring - already_pending
    removed_fingerprints = list(already_pending)

    changed = 0
    deactivated = 0
    changed_ids = []
    change_reasons: Counter[str] = Counter()
    try:
        for start in range(0, len(changed_fingerprints), batch_size):
            fingerprints = changed_fingerprints[start : start + batch_size]
            jobs = [snapshot.jobs_by_fingerprint[value] for value in fingerprints]
            rows, _ = build_job_rows(jobs)
            result = await session.execute(changed_only_job_upsert(rows))
            returned = result.fetchall()
            ids = [row[0] for row in returned]
            change_reasons += count_change_reasons(returned)
            changed_ids.extend(ids)
            changed += len(ids)

        other_board_guard = _not_present_on_another_board(
            normalized_source,
            company_slug,
        )
        for start in range(0, len(removed_fingerprints), batch_size):
            fingerprints = removed_fingerprints[start : start + batch_size]
            result = await session.execute(
                update(Job)
                .where(
                    Job.fingerprint.in_(fingerprints),
                    Job.is_active.is_(True),
                    Job.source != JobSource.manual,
                    other_board_guard,
                )
                .values(is_active=False)
                .returning(Job.id)
            )
            ids = [row[0] for row in result.fetchall()]
            changed_ids.extend(ids)
            # Production UPDATE ... RETURNING yields IDs. The lightweight unit
            # double models only rowcount, so retain that equivalent fallback.
            deactivated += len(ids) or _rowcount(result)

        persisted_snapshot = snapshot
        if newly_missing or carried:
            persisted_manifest = dict(snapshot.manifest)
            for fingerprint in newly_missing:
                persisted_manifest[fingerprint] = _PENDING_PREFIX + old_manifest[fingerprint]
            for fingerprint in carried:
                if counted:
                    prefix, count, bare = _split_entry(old_manifest[fingerprint])
                    persisted_manifest[fingerprint] = f"{prefix}c{count + 1}:{bare}"
                else:
                    persisted_manifest[fingerprint] = old_manifest[fingerprint]
            if preserve_missing and persisted_manifest == old_manifest:
                now = datetime.now(timezone.utc)
                if verified and current is not None and _needs_verify_refresh(current, now):
                    await _refresh_verified(session, normalized_source, company_slug, now)
                return BoardReconcileStats(settled=False)
            persisted_snapshot = BoardSnapshot(
                board_hash=hashlib.sha256(canonical_json(persisted_manifest)).hexdigest(),
                manifest=persisted_manifest,
                jobs_by_fingerprint=snapshot.jobs_by_fingerprint,
                # Bounded carries are not listed: they must not inflate the count
                # the next fetch is compared against for a suspicious drop.
                # Uncounted (suspicious) carries do count, keeping the guard armed.
                listed_count=len(persisted_manifest) - len(carried) if counted else None,
            )

        await session.execute(_snapshot_upsert(normalized_source, company_slug, persisted_snapshot, verified=verified))
        await _write_memberships(session, normalized_source, company_slug, old_manifest, persisted_snapshot.manifest)
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    await invalidate_job_detail_cache(changed_ids)

    return BoardReconcileStats(
        changed=changed,
        deactivated=deactivated,
        snapshot_changed=True,
        change_reasons=change_reasons,
        settled=not bool(newly_missing or carried),
    )
