from __future__ import annotations

from pipeline.stages.ingest.board_processing import is_suspicious_board_drop as _is_suspicious_board_drop


def test_no_previous_snapshot_is_never_suspicious() -> None:
    assert _is_suspicious_board_drop(0, 0, ratio=0.5, min_count=20) is False
    assert _is_suspicious_board_drop(0, 5, ratio=0.5, min_count=20) is False


def test_fully_empty_fetch_is_suspicious_regardless_of_board_size() -> None:
    assert _is_suspicious_board_drop(3, 0, ratio=0.5, min_count=20) is True
    assert _is_suspicious_board_drop(500, 0, ratio=0.5, min_count=20) is True


def test_small_board_organic_turnover_is_not_suspicious() -> None:
    # Losing 1 of 3 jobs is a >50% drop by ratio, but the board is below
    # min_count, so ordinary single-job closures don't trip the guard.
    assert _is_suspicious_board_drop(3, 1, ratio=0.5, min_count=20) is False


def test_large_board_partial_drop_is_suspicious() -> None:
    # 100 -> 40 is a 60% drop on a board well above min_count.
    assert _is_suspicious_board_drop(100, 40, ratio=0.5, min_count=20) is True


def test_large_board_modest_drop_is_not_suspicious() -> None:
    # 100 -> 60 is only a 40% drop, under the 50% ratio threshold.
    assert _is_suspicious_board_drop(100, 60, ratio=0.5, min_count=20) is False


def test_drop_below_min_count_threshold_is_not_suspicious() -> None:
    # Board has exactly min_count - 1 previous jobs, so the ratio check
    # doesn't apply even though the drop is severe.
    assert _is_suspicious_board_drop(19, 1, ratio=0.5, min_count=20) is False


def test_boundary_at_min_count_applies_ratio_check() -> None:
    assert _is_suspicious_board_drop(20, 9, ratio=0.5, min_count=20) is True
    assert _is_suspicious_board_drop(20, 10, ratio=0.5, min_count=20) is False


# --- last_verified_at wiring -------------------------------------------------

from contextlib import nullcontext  # noqa: E402
from dataclasses import replace  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from uuid import uuid4  # noqa: E402

import pytest  # noqa: E402

from pipeline.domain import JobSchema  # noqa: E402
from pipeline.repositories.board_snapshots import BoardReconcileStats  # noqa: E402
from pipeline.stages.ingest import board_processing  # noqa: E402
from pipeline.stages.ingest.board_processing import IngestTotals  # noqa: E402
from pipeline.stages.ingest.source_stream import BoardFetchResult  # noqa: E402


def _posting(n: int) -> JobSchema:
    return JobSchema(
        source="greenhouse",
        title=f"Intern {n}",
        company="Example",
        location="Remote",
        apply_url=f"https://example.invalid/jobs/{n}",
        description_text="A detailed internship description for the board test.",
    )


def _process_kwargs(bootstrap: bool) -> dict:
    return dict(
        bootstrap=bootstrap,
        sync_id=uuid4(),
        upsert_batch_size=100,
        suspicious_drop_ratio=0.5,
        suspicious_drop_min_count=20,
        totals=IngestTotals(),
    )


def _retired(slug: str = "gone") -> BoardFetchResult:
    return BoardFetchResult(
        source="greenhouse",
        slug=slug,
        jobs=[],
        error={"step": "ingest", "source": "greenhouse", "slug": slug, "error_type": "http_404_confirmed"},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("board", "verified"), [(BoardFetchResult("greenhouse", "ok", [_posting(1)]), True), (_retired(), False)]
)
async def test_reconcile_is_verified_only_for_trusted_fetches(monkeypatch, board, verified) -> None:
    seen: dict = {}

    async def _reconcile(_db, _source, _slug, _snapshot, *, batch_size, verified):
        seen["verified"] = verified
        return BoardReconcileStats()

    async def _not_suspicious(*_a, **_k):
        return False

    monkeypatch.setattr(board_processing, "reconcile_board", _reconcile)
    monkeypatch.setattr(board_processing, "_should_preserve_suspicious_drop", _not_suspicious)

    await board_processing.process_ingest_board(object(), board, **_process_kwargs(bootstrap=False))

    assert seen == {"verified": verified}


@pytest.mark.asyncio
async def test_suspicious_drop_still_upserts_but_deactivates_nothing_and_is_unverified(monkeypatch) -> None:
    seen: dict = {}

    async def _reconcile(_db, _source, _slug, _snapshot, *, batch_size, verified, preserve_missing):
        seen.update(verified=verified, preserve_missing=preserve_missing)
        return BoardReconcileStats(changed=1, deactivated=0, snapshot_changed=True)

    async def _load(*_a, **_k):
        return SimpleNamespace(job_count=100)

    monkeypatch.setattr(board_processing, "reconcile_board", _reconcile)
    monkeypatch.setattr(board_processing, "load_snapshot", _load)
    board = BoardFetchResult("greenhouse", "shrunk", [_posting(1)])
    kwargs = _process_kwargs(bootstrap=False)

    await board_processing.process_ingest_board(object(), board, **kwargs)

    assert seen == {"verified": False, "preserve_missing": True}
    assert kwargs["totals"].boards_incomplete == 1
    assert kwargs["totals"].total_changed == 1
    assert kwargs["totals"].total_deactivated == 0


@pytest.mark.asyncio
async def test_board_dropping_to_zero_is_preserved_not_frozen(monkeypatch) -> None:
    seen: dict = {}

    async def _reconcile(_db, _source, _slug, snapshot, *, batch_size, verified, preserve_missing):
        seen.update(jobs=len(snapshot.manifest), preserve_missing=preserve_missing)
        return BoardReconcileStats()

    async def _load(*_a, **_k):
        return SimpleNamespace(job_count=5)

    monkeypatch.setattr(board_processing, "reconcile_board", _reconcile)
    monkeypatch.setattr(board_processing, "load_snapshot", _load)
    kwargs = _process_kwargs(bootstrap=False)

    await board_processing.process_ingest_board(object(), BoardFetchResult("greenhouse", "empty", []), **kwargs)

    assert seen == {"jobs": 0, "preserve_missing": True}
    assert kwargs["totals"].boards_incomplete == 1


@pytest.mark.asyncio
async def test_partial_board_upserts_without_deactivating_and_stays_verified(monkeypatch) -> None:
    seen: dict = {}

    async def _reconcile(_db, _source, _slug, _snapshot, *, batch_size, verified, preserve_missing, carry_limit):
        seen.update(verified=verified, preserve_missing=preserve_missing, carry_limit=carry_limit)
        return BoardReconcileStats(changed=1, snapshot_changed=True)

    async def _not_suspicious(*_a, **_k):
        return False

    monkeypatch.setattr(board_processing, "reconcile_board", _reconcile)
    monkeypatch.setattr(board_processing, "_should_preserve_suspicious_drop", _not_suspicious)
    board = BoardFetchResult("rippling", "acme", [_posting(1)], partial=True)
    kwargs = _process_kwargs(bootstrap=False)

    await board_processing.process_ingest_board(object(), board, **kwargs)

    assert seen == {"verified": True, "preserve_missing": True, "carry_limit": board_processing.MAX_CARRIES}
    assert kwargs["totals"].boards_incomplete == 0
    assert kwargs["totals"].total_changed == 1


@pytest.mark.asyncio
async def test_partial_and_suspicious_board_follows_the_suspicious_rules(monkeypatch) -> None:
    seen: dict = {}

    async def _reconcile(_db, _source, _slug, _snapshot, *, batch_size, verified, **flags):
        seen.update(verified=verified, **flags)
        return BoardReconcileStats()

    async def _load(*_a, **_k):
        return SimpleNamespace(job_count=100)

    monkeypatch.setattr(board_processing, "reconcile_board", _reconcile)
    monkeypatch.setattr(board_processing, "load_snapshot", _load)
    kwargs = _process_kwargs(bootstrap=False)

    await board_processing.process_ingest_board(
        object(), BoardFetchResult("rippling", "acme", [_posting(1)], partial=True), **kwargs
    )

    # unbounded, uncounted carry and unverified: no carry_limit passed
    assert seen == {"verified": False, "preserve_missing": True}
    assert kwargs["totals"].boards_incomplete == 1


@pytest.mark.asyncio
async def test_partial_bootstrap_board_is_treated_as_failed_fetch(monkeypatch) -> None:
    async def _persist(*_a, **_k):
        raise AssertionError("a partial board must not become a bootstrap snapshot")

    monkeypatch.setattr(board_processing, "persist_bootstrap_snapshot", _persist)
    kwargs = _process_kwargs(bootstrap=True)

    await board_processing.process_ingest_board(
        object(), BoardFetchResult("rippling", "acme", [_posting(1)], partial=True), **kwargs
    )

    assert kwargs["totals"].boards_incomplete == 1


@pytest.mark.asyncio
async def test_suspicious_board_whose_reconcile_raises_is_not_counted_twice(monkeypatch) -> None:
    async def _reconcile(*_a, **_k):
        raise RuntimeError("db down")

    async def _load(*_a, **_k):
        return SimpleNamespace(job_count=100)

    monkeypatch.setattr(board_processing, "reconcile_board", _reconcile)
    monkeypatch.setattr(board_processing, "load_snapshot", _load)
    kwargs = _process_kwargs(bootstrap=False)

    with pytest.raises(RuntimeError):
        await board_processing.process_ingest_board(
            object(), BoardFetchResult("greenhouse", "shrunk", [_posting(1)]), **kwargs
        )

    assert kwargs["totals"].boards_incomplete == 0  # the caller counts a raised board once


@pytest.mark.asyncio
async def test_bootstrap_persists_confirmed_404_unverified(monkeypatch) -> None:
    seen: dict = {}

    async def _persist(_db, _source, _slug, _snapshot, *, verified=True):
        seen["verified"] = verified

    monkeypatch.setattr(board_processing, "persist_bootstrap_snapshot", _persist)

    await board_processing.process_ingest_board(object(), _retired(), **_process_kwargs(bootstrap=True))

    assert seen == {"verified": False}


def _located(**fields) -> JobSchema:
    return _posting(1).model_copy(update={"source": "smartrecruiters", **fields})


def test_source_location_is_normalized() -> None:
    job = board_processing.with_source_location(_located(city="bangalore", state=None, country="in"))

    assert (job.city, job.state, job.country) == ("Bangalore", None, "India")


def test_unusable_source_location_is_cleared_for_cleanup() -> None:
    # Lever sends only a country; keeping it would stop cleanup from parsing
    # the city out of the free-text location.
    job = board_processing.with_source_location(_located(country="US"))

    assert (job.city, job.state, job.country) == (None, None, None)


def test_job_without_source_location_is_returned_unchanged() -> None:
    job = _posting(1)

    assert board_processing.with_source_location(job) is job


@pytest.mark.asyncio
async def test_reconciled_snapshot_carries_normalized_source_location(monkeypatch) -> None:
    seen: dict = {}

    async def _reconcile(_db, _source, _slug, snapshot, *, batch_size, verified):
        seen["jobs"] = list(snapshot.jobs_by_fingerprint.values())
        return BoardReconcileStats()

    async def _not_suspicious(*_a, **_k):
        return False

    monkeypatch.setattr(board_processing, "reconcile_board", _reconcile)
    monkeypatch.setattr(board_processing, "_should_preserve_suspicious_drop", _not_suspicious)
    board = BoardFetchResult("smartrecruiters", "acme", [_located(city="NEW YORK", state="NY", country="us")])

    await board_processing.process_ingest_board(object(), board, **_process_kwargs(bootstrap=False))

    [job] = seen["jobs"]
    assert (job.city, job.state, job.country) == ("New York", "New York", "United States")


# --- postings listed but not fetched again ------------------------------------


def _sr_posting(posting_id: str) -> JobSchema:
    return JobSchema(
        source="smartrecruiters",
        title=f"Intern {posting_id}",
        company="Acme",
        location="Remote",
        apply_url=f"https://jobs.smartrecruiters.com/Acme/{posting_id}-intern",
        description_text="A detailed internship description for the board test.",
    )


def _stored_entries(*posting_ids: str):
    from pipeline.domain.job_identity import fingerprint_for

    return [
        (fingerprint_for(_sr_posting(i)), f"hash-{i}", _sr_posting(i).apply_url) for i in posting_ids
    ] + [("unrelated-fp", "hash-x", "https://jobs.smartrecruiters.com/Acme/999-other")]


@pytest.mark.asyncio
async def test_unchanged_postings_keep_their_stored_entries(monkeypatch) -> None:
    from pipeline.domain.job_identity import fingerprint_for

    seen: dict = {}

    async def _reconcile(_db, _source, _slug, snapshot, *, batch_size, verified):
        seen.update(manifest=dict(snapshot.manifest), jobs=set(snapshot.jobs_by_fingerprint))
        return BoardReconcileStats()

    async def _entries(_db, source, slug):
        assert (source, slug) == ("smartrecruiters", "Acme")
        return _stored_entries("1", "2")

    async def _not_suspicious(*_a, **_k):
        return False

    monkeypatch.setattr(board_processing, "reconcile_board", _reconcile)
    monkeypatch.setattr(board_processing, "load_settled_board_entries", _entries)
    monkeypatch.setattr(board_processing, "_should_preserve_suspicious_drop", _not_suspicious)
    board = BoardFetchResult(
        "smartrecruiters", "Acme", [_sr_posting("3")], unchanged_posting_ids=frozenset({"1", "2"})
    )
    kwargs = _process_kwargs(bootstrap=False)

    listed = await board_processing.process_ingest_board(object(), board, **kwargs)

    one, two, three = (fingerprint_for(_sr_posting(i)) for i in "123")
    assert seen["manifest"][one] == "hash-1"
    assert seen["manifest"][two] == "hash-2"
    assert set(seen["manifest"]) == {one, two, three}
    assert seen["jobs"] == {three}
    assert listed == 3
    assert kwargs["totals"].total_fetched == 3


@pytest.mark.asyncio
async def test_unchanged_posting_without_a_stored_entry_makes_the_board_partial(monkeypatch) -> None:
    seen: dict = {}

    async def _reconcile(_db, _source, _slug, snapshot, *, batch_size, verified, preserve_missing, carry_limit):
        seen.update(entries=len(snapshot.manifest), preserve_missing=preserve_missing, carry_limit=carry_limit)
        return BoardReconcileStats()

    async def _entries(*_a):
        return _stored_entries("1")

    async def _not_suspicious(*_a, **_k):
        return False

    monkeypatch.setattr(board_processing, "reconcile_board", _reconcile)
    monkeypatch.setattr(board_processing, "load_settled_board_entries", _entries)
    monkeypatch.setattr(board_processing, "_should_preserve_suspicious_drop", _not_suspicious)
    board = BoardFetchResult("smartrecruiters", "Acme", [], unchanged_posting_ids=frozenset({"1", "2"}))

    await board_processing.process_ingest_board(object(), board, **_process_kwargs(bootstrap=False))

    assert seen == {"entries": 1, "preserve_missing": True, "carry_limit": board_processing.MAX_CARRIES}


@pytest.mark.asyncio
async def test_bootstrap_board_with_an_unresolved_unchanged_posting_is_skipped(monkeypatch) -> None:
    async def _entries(*_a):
        return []

    async def _fail(*_a, **_k):
        raise AssertionError("must not persist")

    monkeypatch.setattr(board_processing, "load_settled_board_entries", _entries)
    monkeypatch.setattr(board_processing, "persist_bootstrap_snapshot", _fail)
    board = BoardFetchResult("smartrecruiters", "Acme", [], unchanged_posting_ids=frozenset({"1"}))
    kwargs = _process_kwargs(bootstrap=True)

    assert await board_processing.process_ingest_board(object(), board, **kwargs) == 0
    assert kwargs["totals"].boards_incomplete == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stored", "partial"),
    [
        (("1", "2"), False),  # every failed posting has a stored entry: a normal reconcile
        (("1",), True),  # "2" is new: nothing to keep, so the board is partial
    ],
)
async def test_failed_postings_keep_their_stored_entries(monkeypatch, stored, partial) -> None:
    from pipeline.domain.job_identity import fingerprint_for

    seen: dict = {}

    async def _reconcile(_db, _source, _slug, snapshot, *, batch_size, verified, **preserve):
        seen.update(manifest=dict(snapshot.manifest), verified=verified, preserve=preserve)
        return BoardReconcileStats()

    async def _entries(*_a):
        return _stored_entries(*stored)

    async def _not_suspicious(*_a, **_k):
        return False

    monkeypatch.setattr(board_processing, "reconcile_board", _reconcile)
    monkeypatch.setattr(board_processing, "load_settled_board_entries", _entries)
    monkeypatch.setattr(board_processing, "_should_preserve_suspicious_drop", _not_suspicious)
    board = BoardFetchResult(
        "smartrecruiters",
        "Acme",
        [],
        partial=True,
        unchanged_posting_ids=frozenset({"1"}),
        failed_posting_ids=frozenset({"2"}),
    )

    await board_processing.process_ingest_board(object(), board, **_process_kwargs(bootstrap=False))

    kept = {fingerprint_for(_sr_posting(i)): f"hash-{i}" for i in stored}
    assert seen["manifest"] == kept
    assert seen["verified"] is True
    expected = {"preserve_missing": True, "carry_limit": board_processing.MAX_CARRIES} if partial else {}
    assert seen["preserve"] == expected


@pytest.mark.asyncio
async def test_a_board_that_was_not_requested_is_counted_but_never_verified() -> None:
    board = BoardFetchResult("workable", "quiet", [], unchanged_job_count=7, requested=False)
    kwargs = _process_kwargs(bootstrap=False)

    # ``object()`` has no session methods: any read or write would raise.
    assert await board_processing.process_ingest_board(object(), board, **kwargs) == 7

    totals = kwargs["totals"]
    assert (totals.total_fetched, totals.boards_fetched, totals.boards_unchanged) == (7, 1, 1)
    assert (totals.boards_not_requested, totals.boards_incomplete) == (1, 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("fails", [False, True])
async def test_a_retired_slug_in_cooldown_is_not_requested_unless_its_processing_fails(monkeypatch, fails) -> None:
    async def _reconcile(*_a, **_k):
        if fails:
            raise RuntimeError("db down")
        return BoardReconcileStats()

    monkeypatch.setattr(board_processing, "reconcile_board", _reconcile)
    kwargs = _process_kwargs(bootstrap=False)
    board = replace(_retired(), requested=False)

    with pytest.raises(RuntimeError) if fails else nullcontext():
        await board_processing.process_ingest_board(object(), board, **kwargs)

    # A raised board is counted incomplete by the caller, so it must stay in the ratio's base.
    assert kwargs["totals"].boards_not_requested == (0 if fails else 1)
