from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import DBAPIError

from pipeline.domain import JobSchema
from pipeline.domain.job_identity import fingerprint_for
from pipeline.domain.board_snapshot import build_board_snapshot
from pipeline.repositories import board_snapshots


def _job(url: str, title: str = "Software Engineer Intern") -> JobSchema:
    return JobSchema(
        source="greenhouse",
        title=title,
        company="Example",
        location="Remote",
        apply_url=url,
        description_text="A detailed internship description.",
    )


def _manifest_of(current):
    """Stand-in for load_manifest: the test's ``current.manifest`` is the stored membership."""

    async def _load_manifest(*_args, **_kwargs):
        return dict(current.manifest)

    return _load_manifest


def _membership_rows(statement) -> dict[str, tuple[str, bool]]:
    params = statement.compile(dialect=postgresql.dialect()).params
    rows: dict[str, tuple[str, bool]] = {}
    index = 0
    while f"fingerprint_m{index}" in params:
        rows[params[f"fingerprint_m{index}"]] = (params[f"content_hash_m{index}"], params[f"pending_m{index}"])
        index += 1
    return rows


def _sql(statement) -> str:
    return str(statement.compile(dialect=postgresql.dialect()))


class _Result:
    def __init__(self, *, rows=None, rowcount=0):
        self._rows = rows or []
        self.rowcount = rowcount

    def fetchall(self):
        return list(self._rows)


class _Session:
    def __init__(self):
        self.statements = []
        self.commits = 0
        self.rollbacks = 0

    async def execute(self, statement):
        self.statements.append(statement)
        if len(self.statements) == 1:
            return _Result(rows=[("changed",)])
        if len(self.statements) == 2:
            return _Result(rowcount=1)
        return _Result()

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1


@pytest.mark.asyncio
async def test_unchanged_board_performs_no_writes_or_commit(monkeypatch) -> None:
    snapshot = build_board_snapshot([_job("https://example.com/jobs/1")])
    current = SimpleNamespace(
        board_hash=snapshot.board_hash,
        manifest=snapshot.manifest,
        last_verified_at=datetime.now(timezone.utc) - timedelta(hours=1),
    )

    load_options = []

    async def _load(*_args, **kwargs):
        load_options.append(kwargs)
        return current

    monkeypatch.setattr(board_snapshots, "load_snapshot", _load)
    monkeypatch.setattr(board_snapshots, "load_manifest", _manifest_of(current))
    session = _Session()

    stats = await board_snapshots.reconcile_board(
        session,
        "greenhouse",
        "example",
        snapshot,
    )

    assert stats.snapshot_changed is False
    assert session.statements == []
    assert session.commits == 0
    assert session.rollbacks == 0
    assert load_options == [{}]


@pytest.mark.asyncio
async def test_first_miss_is_carried_forward_as_pending_not_deactivated(monkeypatch) -> None:
    removed = _job("https://example.com/jobs/removed")
    changed = _job("https://example.com/jobs/changed", title="New title")
    snapshot = build_board_snapshot([changed])
    removed_fingerprint = fingerprint_for(removed)
    current = SimpleNamespace(
        board_hash="old-hash",
        manifest={
            removed_fingerprint: "removed-hash",
            fingerprint_for(changed): "old-content-hash",
        },
    )

    async def _load(*_args, **_kwargs):
        return current

    monkeypatch.setattr(board_snapshots, "load_snapshot", _load)
    monkeypatch.setattr(board_snapshots, "load_manifest", _manifest_of(current))
    session = _Session()

    stats = await board_snapshots.reconcile_board(
        session,
        "greenhouse",
        "example",
        snapshot,
        batch_size=100,
    )

    # A single missed fetch doesn't deactivate - it's carried forward.
    assert stats.deactivated == 0
    assert stats.snapshot_changed is True
    # job upsert, snapshot upsert, one membership upsert; nothing deleted.
    assert len(session.statements) == 3
    assert _sql(session.statements[1]).startswith("INSERT INTO job_board_snapshots")
    members = _membership_rows(session.statements[2])
    assert members[removed_fingerprint] == ("removed-hash", True)
    assert members[fingerprint_for(changed)] == (snapshot.manifest[fingerprint_for(changed)], False)
    assert session.commits == 1
    assert session.rollbacks == 0


@pytest.mark.asyncio
async def test_second_consecutive_miss_deactivates_and_drops_from_manifest(monkeypatch) -> None:
    removed = _job("https://example.com/jobs/removed")
    changed = _job("https://example.com/jobs/changed", title="New title")
    snapshot = build_board_snapshot([changed])
    removed_fingerprint = fingerprint_for(removed)
    current = SimpleNamespace(
        board_hash="old-hash",
        manifest={
            removed_fingerprint: "pending:removed-hash",
            fingerprint_for(changed): "old-content-hash",
        },
    )

    async def _load(*_args, **_kwargs):
        return current

    monkeypatch.setattr(board_snapshots, "load_snapshot", _load)
    monkeypatch.setattr(board_snapshots, "load_manifest", _manifest_of(current))
    session = _Session()

    stats = await board_snapshots.reconcile_board(
        session,
        "greenhouse",
        "example",
        snapshot,
        batch_size=100,
    )

    assert stats.deactivated == 1
    assert stats.snapshot_changed is True
    # job upsert, deactivation, snapshot upsert, membership delete, membership upsert.
    assert len(session.statements) == 5
    # The other-board guard is an indexed membership lookup, not a JSONB scan.
    assert "job_board_memberships.fingerprint = jobs.fingerprint" in _sql(session.statements[1])
    delete_sql = _sql(session.statements[3])
    assert delete_sql.startswith("DELETE FROM job_board_memberships")
    assert removed_fingerprint in session.statements[3].compile().params["fingerprint_1"]
    members = _membership_rows(session.statements[4])
    assert removed_fingerprint not in members
    assert members[fingerprint_for(changed)] == (snapshot.manifest[fingerprint_for(changed)], False)
    assert session.commits == 1
    assert session.rollbacks == 0


def _preserve_setup(monkeypatch, manifest):
    current = SimpleNamespace(
        board_hash="old-hash", manifest=manifest, last_verified_at=datetime.now(timezone.utc) - timedelta(days=3)
    )

    async def _load(*_args, **_kwargs):
        return current

    monkeypatch.setattr(board_snapshots, "load_snapshot", _load)
    monkeypatch.setattr(board_snapshots, "load_manifest", _manifest_of(current))
    return _Session()


@pytest.mark.asyncio
async def test_suspicious_preserve_upserts_new_jobs_and_carries_missing_untouched(monkeypatch) -> None:
    gone = _job("https://example.com/jobs/gone")
    pending_gone = _job("https://example.com/jobs/pending-gone")
    fresh = _job("https://example.com/jobs/fresh")
    snapshot = build_board_snapshot([fresh])
    session = _preserve_setup(
        monkeypatch, {fingerprint_for(gone): "gone-hash", fingerprint_for(pending_gone): "pending:pg-hash"}
    )

    stats = await board_snapshots.reconcile_board(
        session, "greenhouse", "example", snapshot, batch_size=100, verified=False, preserve_missing=True
    )

    assert stats.deactivated == 0
    # job upsert, snapshot upsert, one membership upsert; no UPDATE jobs, no DELETE.
    sqls = [_sql(statement) for statement in session.statements]
    assert len(sqls) == 3
    assert not any(sql.startswith(("UPDATE jobs", "DELETE")) for sql in sqls)
    members = _membership_rows(session.statements[2])
    # The new posting is recorded; missing ones are neither written nor counted nor striked.
    assert members == {fingerprint_for(fresh): (snapshot.manifest[fingerprint_for(fresh)], False)}
    # Carried entries keep counting towards job_count, so the next identical fetch is suspicious again.
    assert session.statements[1].compile(dialect=postgresql.dialect()).params["job_count"] == 3
    assert session.commits == 1


@pytest.mark.asyncio
async def test_partial_preserve_counts_carries_and_excludes_them_from_job_count(monkeypatch) -> None:
    gone = _job("https://example.com/jobs/gone")
    pending_gone = _job("https://example.com/jobs/pending-gone")
    fresh = _job("https://example.com/jobs/fresh")
    snapshot = build_board_snapshot([fresh])
    session = _preserve_setup(
        monkeypatch, {fingerprint_for(gone): "gone-hash", fingerprint_for(pending_gone): "pending:pg-hash"}
    )

    await board_snapshots.reconcile_board(
        session,
        "greenhouse",
        "example",
        snapshot,
        batch_size=100,
        preserve_missing=True,
        carry_limit=board_snapshots.MAX_CARRIES,
    )

    members = _membership_rows(session.statements[2])
    assert members[fingerprint_for(gone)] == ("c1:gone-hash", False)
    assert members[fingerprint_for(pending_gone)] == ("c1:pg-hash", True)
    assert session.statements[1].compile(dialect=postgresql.dialect()).params["job_count"] == 1


@pytest.mark.asyncio
async def test_carry_counter_increments_and_resets_when_listed_again(monkeypatch) -> None:
    gone = fingerprint_for(_job("https://example.com/jobs/gone"))
    back = _job("https://example.com/jobs/back")
    snapshot = build_board_snapshot([back])
    session = _preserve_setup(monkeypatch, {gone: "c2:gone-hash", fingerprint_for(back): "c1:stale"})

    await board_snapshots.reconcile_board(
        session,
        "greenhouse",
        "example",
        snapshot,
        batch_size=100,
        preserve_missing=True,
        carry_limit=board_snapshots.MAX_CARRIES,
    )

    members = _membership_rows(session.statements[-1])
    assert members[gone] == ("c3:gone-hash", False)
    assert members[fingerprint_for(back)] == (snapshot.manifest[fingerprint_for(back)], False)


@pytest.mark.asyncio
async def test_entry_carried_max_times_follows_the_normal_two_strike_rule(monkeypatch) -> None:
    gone = fingerprint_for(_job("https://example.com/jobs/gone"))
    gone_pending = fingerprint_for(_job("https://example.com/jobs/gone-pending"))
    fresh = _job("https://example.com/jobs/fresh")
    carries = board_snapshots.MAX_CARRIES
    session = _preserve_setup(
        monkeypatch, {gone: f"c{carries}:h1", gone_pending: f"pending:c{carries}:h2"}
    )

    stats = await board_snapshots.reconcile_board(
        session,
        "greenhouse",
        "example",
        build_board_snapshot([fresh]),
        batch_size=100,
        preserve_missing=True,
        carry_limit=carries,
    )

    # first miss becomes pending (strike one); the already pending one is deactivated
    assert stats.deactivated == 1
    members = _membership_rows(session.statements[-1])
    assert members[gone] == (f"c{carries}:h1", True)
    assert gone_pending not in members


@pytest.mark.asyncio
async def test_deactivation_excludes_manual_jobs(monkeypatch) -> None:
    removed = _job("https://example.com/jobs/removed")
    changed = _job("https://example.com/jobs/changed", title="New title")
    snapshot = build_board_snapshot([changed])
    current = SimpleNamespace(
        board_hash="old-hash",
        manifest={fingerprint_for(removed): "pending:removed-hash"},
    )

    async def _load(*_args, **_kwargs):
        return current

    monkeypatch.setattr(board_snapshots, "load_snapshot", _load)
    monkeypatch.setattr(board_snapshots, "load_manifest", _manifest_of(current))
    session = _Session()
    await board_snapshots.reconcile_board(session, "greenhouse", "example", snapshot, batch_size=100)

    deactivate_sql = str(session.statements[1].compile(dialect=postgresql.dialect()))
    assert "jobs.source !=" in deactivate_sql
    params = session.statements[1].compile(dialect=postgresql.dialect()).params
    assert board_snapshots.JobSource.manual in params.values()


def _unchanged_current(snapshot, *, verified_ago: timedelta):
    return SimpleNamespace(
        board_hash=snapshot.board_hash,
        manifest=snapshot.manifest,
        last_verified_at=datetime.now(timezone.utc) - verified_ago,
    )


@pytest.mark.asyncio
async def test_unchanged_board_refreshes_stale_verification_with_one_narrow_update(monkeypatch) -> None:
    snapshot = build_board_snapshot([_job("https://example.com/jobs/1")])
    current = _unchanged_current(snapshot, verified_ago=timedelta(days=2))

    async def _load(*_args, **_kwargs):
        return current

    monkeypatch.setattr(board_snapshots, "load_snapshot", _load)
    monkeypatch.setattr(board_snapshots, "load_manifest", _manifest_of(current))
    session = _Session()

    stats = await board_snapshots.reconcile_board(session, "greenhouse", "example", snapshot)

    assert stats.snapshot_changed is False
    assert len(session.statements) == 1
    sql = str(session.statements[0].compile(dialect=postgresql.dialect()))
    assert sql.startswith("UPDATE job_board_snapshots SET last_verified_at=")
    assert "job_board_memberships" not in sql
    assert session.commits == 1


@pytest.mark.asyncio
async def test_unverified_unchanged_board_is_not_refreshed(monkeypatch) -> None:
    """A confirmed-404 board must keep ageing towards retirement."""
    snapshot = build_board_snapshot([])
    current = _unchanged_current(snapshot, verified_ago=timedelta(days=2))

    async def _load(*_args, **_kwargs):
        return current

    monkeypatch.setattr(board_snapshots, "load_snapshot", _load)
    monkeypatch.setattr(board_snapshots, "load_manifest", _manifest_of(current))
    session = _Session()

    await board_snapshots.reconcile_board(session, "greenhouse", "example", snapshot, verified=False)

    assert session.statements == []
    assert session.commits == 0


def test_snapshot_upsert_only_refreshes_verification_when_verified() -> None:
    snapshot = build_board_snapshot([_job("https://example.com/jobs/1")])

    verified = str(
        board_snapshots._snapshot_upsert(board_snapshots.JobSource.greenhouse, "x", snapshot).compile(
            dialect=postgresql.dialect()
        )
    )
    unverified = str(
        board_snapshots._snapshot_upsert(board_snapshots.JobSource.greenhouse, "x", snapshot, verified=False).compile(
            dialect=postgresql.dialect()
        )
    )

    assert "last_verified_at = excluded.last_verified_at" in verified
    assert "last_verified_at = excluded.last_verified_at" not in unverified
    # A brand-new row always starts verified.
    assert "last_verified_at" in unverified.split("ON CONFLICT")[0]


def test_snapshot_upsert_does_not_write_manifest() -> None:
    """F-0307 Phase 1: job_board_snapshots.manifest is no longer dual-written."""
    snapshot = build_board_snapshot([_job("https://example.com/jobs/1")])
    compiled = board_snapshots._snapshot_upsert(
        board_snapshots.JobSource.greenhouse, "x", snapshot
    ).compile(dialect=postgresql.dialect())
    sql = str(compiled)

    assert "manifest" not in sql
    assert "manifest" not in compiled.params


@pytest.mark.asyncio
async def test_membership_writes_touch_only_rows_that_differ() -> None:
    session = _Session()
    old = {"kept": "h1", "rehashed": "h2", "goes-pending": "h3", "returns": "pending:h4", "dropped": "pending:h5"}
    new = {"kept": "h1", "rehashed": "h2b", "goes-pending": "pending:h3", "returns": "h4b", "added": "h6"}

    await board_snapshots._write_memberships(session, board_snapshots.JobSource.greenhouse, "example", old, new)

    assert len(session.statements) == 2
    assert session.statements[0].compile().params["fingerprint_1"] == ["dropped"]
    assert _membership_rows(session.statements[1]) == {
        "rehashed": ("h2b", False),
        "goes-pending": ("h3", True),
        "returns": ("h4b", False),
        "added": ("h6", False),
    }
    assert "ON CONFLICT (source, company_slug, fingerprint) DO UPDATE" in _sql(session.statements[1])
    assert session.commits == 0  # the caller's transaction commits


@pytest.mark.asyncio
async def test_unchanged_membership_writes_nothing() -> None:
    session = _Session()
    manifest = {"a": "h1", "b": "pending:h2"}

    await board_snapshots._write_memberships(
        session, board_snapshots.JobSource.greenhouse, "example", manifest, dict(manifest)
    )

    assert session.statements == []


class _Board:
    """A stateful stand-in for one board's rows, to replay several runs against reconcile_board."""

    def __init__(self, monkeypatch, manifest) -> None:
        self.manifest = dict(manifest)
        self.job_count = len(manifest)
        self.board_hash = "initial"
        self.verified_flags: list[bool] = []
        self.deactivation_updates = 0
        board = self

        async def _load(*_a, **_k):
            return SimpleNamespace(
                board_hash=board.board_hash, last_verified_at=datetime.now(timezone.utc), job_count=board.job_count
            )

        async def _load_manifest(*_a, **_k):
            return dict(board.manifest)

        async def _write(_session, _source, _slug, _old, new):
            board.manifest = dict(new)

        def _upsert(_source, _slug, snapshot, *, verified=True):
            board.board_hash, board.job_count = snapshot.board_hash, snapshot.job_count
            board.verified_flags.append(verified)
            return "upsert"

        monkeypatch.setattr(board_snapshots, "load_snapshot", _load)
        monkeypatch.setattr(board_snapshots, "load_manifest", _load_manifest)
        monkeypatch.setattr(board_snapshots, "_write_memberships", _write)
        monkeypatch.setattr(board_snapshots, "_snapshot_upsert", _upsert)

    async def run(self, jobs, **kwargs):
        board = self

        class _S(_Session):
            async def execute(self, statement):
                if str(statement).startswith("UPDATE jobs"):
                    board.deactivation_updates += 1
                return _Result()

        return await board_snapshots.reconcile_board(
            _S(), "greenhouse", "example", build_board_snapshot(jobs), batch_size=100, **kwargs
        )


def _board_jobs(count: int) -> list[JobSchema]:
    return [_job(f"https://example.com/jobs/{i}") for i in range(count)]


@pytest.mark.asyncio
@pytest.mark.parametrize("fetched", [10, 0])
async def test_repeated_suspicious_drops_never_deactivate_and_keep_the_guard_armed(monkeypatch, fetched) -> None:
    jobs = _board_jobs(100)
    board = _Board(monkeypatch, build_board_snapshot(jobs).manifest)

    for _ in range(4):
        # 100 -> 10 (or 0) every run, as the orchestrator calls it for a suspicious drop
        stats = await board.run(jobs[:fetched], preserve_missing=True, verified=False)
        assert stats.deactivated == 0
        assert board.job_count == 100  # still compared against 100: the next identical fetch is suspicious
        assert len(board.manifest) == 100

    assert board.deactivation_updates == 0
    assert all(flag is False for flag in board.verified_flags)
    assert all(not value.startswith("pending:") for value in board.manifest.values())


@pytest.mark.asyncio
async def test_partial_board_deactivates_only_the_failing_posting_after_bounded_runs(monkeypatch) -> None:
    jobs = _board_jobs(25)
    board = _Board(monkeypatch, build_board_snapshot(jobs).manifest)
    failing = fingerprint_for(jobs[0])
    carries = board_snapshots.MAX_CARRIES

    for run in range(1, carries + 2):  # the failing posting is carried, then struck once
        await board.run(jobs[1:], preserve_missing=True, carry_limit=carries, verified=True)
        assert board.deactivation_updates == 0, f"run {run}"
    assert board.manifest[failing].startswith("pending:")

    await board.run(jobs[1:], preserve_missing=True, carry_limit=carries, verified=True)

    assert board.deactivation_updates == 1
    assert failing not in board.manifest
    assert len(board.manifest) == 24  # the others are untouched and nothing keeps growing
    assert all(flag is True for flag in board.verified_flags)


@pytest.mark.asyncio
async def test_load_settled_empty_boards_filters_zero_count_and_no_memberships() -> None:
    from pipeline.infra.models import JobSource

    verified_at = datetime(2026, 12, 1, tzinfo=timezone.utc)
    captured = []

    class _QuerySession:
        async def execute(self, statement):
            captured.append(statement)
            return SimpleNamespace(all=lambda: [(JobSource.workable, "empty-co", verified_at)])

    result = await board_snapshots.load_settled_empty_boards(_QuerySession(), ["workable"])  # type: ignore[arg-type]

    assert result == {("workable", "empty-co"): verified_at}
    sql = _sql(captured[0])
    assert "job_board_snapshots.job_count = %(job_count_1)s" in sql
    assert "NOT (EXISTS" in sql
    assert "job_board_memberships" in sql


@pytest.mark.asyncio
async def test_reconcile_unchanged_board_reads_job_count_before_commit_expires_row(monkeypatch) -> None:
    expired = False

    class _ExpiringSnapshot:
        board_hash = "abc123"
        last_verified_at = datetime.now(timezone.utc) - timedelta(hours=25)

        @property
        def job_count(self) -> int:
            if expired:
                raise AssertionError("job_count accessed after commit expired ORM attributes")
            return 42

    class _ExpiringSession(_Session):
        async def commit(self):
            nonlocal expired
            await super().commit()
            expired = True

    async def _load(*_args, **_kwargs):
        return _ExpiringSnapshot()

    monkeypatch.setattr(board_snapshots, "load_snapshot", _load)
    session = _ExpiringSession()

    matched, count = await board_snapshots.reconcile_unchanged_board(
        session, "lever", "example", "abc123"  # type: ignore[arg-type]
    )

    assert (matched, count) == (True, 42)
    assert session.commits == 1


def _deadlock() -> DBAPIError:
    class _Driver(Exception):
        pgcode = "40P01"

    return DBAPIError.instance(None, None, _Driver("deadlock detected"), Exception)


@pytest.mark.asyncio
async def test_reconcile_is_replayed_after_a_deadlock(monkeypatch) -> None:
    snapshot = build_board_snapshot([_job("https://example.com/jobs/1")])
    monkeypatch.setattr(board_snapshots, "load_snapshot", lambda *_a, **_k: _none())
    monkeypatch.setattr(board_snapshots, "load_manifest", lambda *_a, **_k: _empty())
    sleeps = []

    async def _sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr("pipeline.repositories.db_retry.asyncio.sleep", _sleep)

    class _DeadlockOnce(_Session):
        async def execute(self, statement):
            if not self.statements and not self.rollbacks:
                self.statements.append(statement)
                raise _deadlock()
            return await super().execute(statement)

    session = _DeadlockOnce()

    stats = await board_snapshots.reconcile_board(session, "greenhouse", "example", snapshot)

    assert stats.snapshot_changed is True
    assert session.commits == 1
    assert session.rollbacks >= 1  # rolled back before the replay
    assert len(sleeps) == 1


@pytest.mark.asyncio
async def test_reconcile_does_not_replay_non_retryable_errors(monkeypatch) -> None:
    snapshot = build_board_snapshot([_job("https://example.com/jobs/1")])
    monkeypatch.setattr(board_snapshots, "load_snapshot", lambda *_a, **_k: _none())
    monkeypatch.setattr(board_snapshots, "load_manifest", lambda *_a, **_k: _empty())

    class _Broken(_Session):
        async def execute(self, statement):
            self.statements.append(statement)
            raise RuntimeError("boom")

    session = _Broken()

    with pytest.raises(RuntimeError):
        await board_snapshots.reconcile_board(session, "greenhouse", "example", snapshot)

    assert len(session.statements) == 1


async def _none():
    return None


async def _empty():
    return {}


@pytest.mark.asyncio
async def test_load_settled_dormant_boards_filters_nonempty_settled_and_old_changed_at() -> None:
    from pipeline.infra.models import JobSource

    verified_at = datetime(2026, 12, 1, tzinfo=timezone.utc)
    captured = []

    class _QuerySession:
        async def execute(self, statement):
            captured.append(statement)
            return SimpleNamespace(all=lambda: [(JobSource.workable, "quiet-co", 12, verified_at)])

    result = await board_snapshots.load_settled_dormant_boards(
        _QuerySession(), ["workable"], active_window_days=2  # type: ignore[arg-type]
    )

    assert result == {("workable", "quiet-co"): (12, verified_at)}
    sql = _sql(captured[0])
    assert "job_board_snapshots.job_count > %(job_count_1)s" in sql
    assert "job_board_snapshots.changed_at < %(changed_at_1)s" in sql
    assert "NOT (EXISTS" in sql
    assert "job_board_memberships" in sql


@pytest.mark.asyncio
async def test_iter_settled_member_jobs_closes_stream_on_early_exit() -> None:
    closed = False

    class _FakeStreamResult:
        def __aiter__(self):
            self._rows = iter(
                [
                    ("co1", "https://example.com/1", None, "Title 1"),
                    ("co2", "https://example.com/2", None, "Title 2"),
                ]
            )
            return self

        async def __anext__(self):
            try:
                return next(self._rows)
            except StopIteration:
                raise StopAsyncIteration

        async def close(self):
            nonlocal closed
            closed = True

    class _StreamSession:
        async def stream(self, _stmt):
            return _FakeStreamResult()

    gen = board_snapshots.iter_settled_member_jobs(_StreamSession(), "greenhouse")  # type: ignore[arg-type]
    first = await gen.__anext__()
    assert first[0] == "co1"
    await gen.aclose()
    assert closed is True


@pytest.mark.asyncio
async def test_reconcile_preserved_early_return_reports_unsettled(monkeypatch) -> None:
    job1 = _job("https://example.com/jobs/1")
    job2 = _job("https://example.com/jobs/2")
    fp1 = fingerprint_for(job1)
    fp2 = fingerprint_for(job2)
    snapshot = build_board_snapshot([job1])
    old_manifest = {fp1: snapshot.manifest[fp1], fp2: "pending:oldhash"}
    current = SimpleNamespace(
        board_hash="old_board_hash",
        manifest=old_manifest,
        last_verified_at=datetime.now(timezone.utc) - timedelta(hours=1),
    )

    monkeypatch.setattr(board_snapshots, "load_snapshot", lambda *_a, **_k: _async_val(current))
    monkeypatch.setattr(board_snapshots, "load_manifest", _manifest_of(current))

    session = _Session()
    stats = await board_snapshots._reconcile_board_once(
        session,  # type: ignore[arg-type]
        "greenhouse",
        "example",
        snapshot,
        verified=False,
        preserve_missing=True,
        carry_limit=None,
    )

    assert stats.settled is False
    assert stats.snapshot_changed is False


async def _async_val(value):
    return value
