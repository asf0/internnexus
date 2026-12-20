from __future__ import annotations

import asyncio
import threading

import pytest

from pipeline.stages.ingest import source_stream


@pytest.fixture(autouse=True)
def _no_404_cache(monkeypatch):
    monkeypatch.setattr(source_stream, "load_slug_404_cache", lambda: {})
    monkeypatch.setattr(source_stream, "save_source_404_cache", lambda _source, _entries: None)


def _stream(slugs, fetch, *, chunk_size, concurrency):
    return source_stream.fetch_source_jobs_streamed(
        "Greenhouse",
        slugs,
        fetch,
        chunk_size=chunk_size,
        api_fetch_concurrency=concurrency,
        not_found_cooldown_hours=1,
    )


@pytest.mark.asyncio
async def test_slow_board_does_not_hold_back_the_rest():
    slugs = ["slow"] + [f"s{i}" for i in range(20)]
    release = threading.Event()
    slow_waited_out = []

    def fetch(slug):
        if slug == "slow":
            # Under fixed chunks every other board waits for this one, so the
            # consumer never sets the event and the wait times out.
            slow_waited_out.append(not release.wait(timeout=5))
        return []

    seen = []
    async for board in _stream(slugs, fetch, chunk_size=5, concurrency=2):
        seen.append(board.slug)
        if len(seen) == len(slugs) - 1:
            release.set()

    assert slow_waited_out == [False]
    assert seen[-1] == "slow"
    assert sorted(seen) == sorted(slugs)


@pytest.mark.asyncio
async def test_window_bounds_boards_started_but_not_consumed():
    slugs = [f"s{i}" for i in range(40)]
    lock = threading.Lock()
    started = 0
    consumed = 0
    max_outstanding = 0

    def fetch(slug):
        nonlocal started, max_outstanding
        with lock:
            started += 1
            max_outstanding = max(max_outstanding, started - consumed)
        return []

    async for _board in _stream(slugs, fetch, chunk_size=4, concurrency=3):
        await asyncio.sleep(0.005)  # stands in for the DB write; fetches keep running
        with lock:
            consumed += 1

    assert consumed == len(slugs)
    # The window, plus the board currently being ingested.
    assert max_outstanding <= 4 + 1


@pytest.mark.asyncio
async def test_abandoned_stream_cancels_pending_fetches():
    slugs = [f"s{i}" for i in range(10)]
    calls = []

    def fetch(slug):
        calls.append(slug)
        return []

    stream = _stream(slugs, fetch, chunk_size=3, concurrency=1)
    first = await anext(stream)
    await stream.aclose()

    assert first.slug in slugs
    # Only the first window was ever scheduled; the rest never started.
    assert len(calls) <= 6


@pytest.mark.asyncio
async def test_consumer_error_with_aclosing_cancels_queued_fetches():
    from contextlib import aclosing

    slugs = [f"s{i}" for i in range(30)]
    calls = []

    def fetch(slug):
        calls.append(slug)
        return []

    with pytest.raises(RuntimeError):
        async with aclosing(_stream(slugs, fetch, chunk_size=5, concurrency=1)) as boards:
            async for _board in boards:
                raise RuntimeError("ingest failed")

    started = len(calls)
    await asyncio.sleep(0.1)
    assert len(calls) == started
    assert started < len(slugs)


def _status_error(status: int):
    import httpx

    request = httpx.Request("GET", "https://example.test/jobs")
    return httpx.HTTPStatusError("failed", request=request, response=httpx.Response(status, request=request))


@pytest.mark.asyncio
async def test_rate_limited_boards_get_a_second_pass():
    attempts: dict[str, int] = {}

    def fetch(slug):
        attempts[slug] = attempts.get(slug, 0) + 1
        if slug in {"b", "d"} and attempts[slug] == 1:
            raise _status_error(429)
        return []

    stats = source_stream.SourceFetchStats(source="greenhouse", configured_slugs=4)
    boards = [
        board
        async for board in source_stream.fetch_source_jobs_streamed(
            "Greenhouse",
            ["a", "b", "c", "d"],
            fetch,
            chunk_size=4,
            api_fetch_concurrency=2,
            not_found_cooldown_hours=1,
            stats=stats,
        )
    ]

    # First-pass successes in order; the second pass yields in completion order.
    assert [board.slug for board in boards[:2]] == ["a", "c"]
    assert {board.slug for board in boards[2:]} == {"b", "d"}
    assert all(board.error is None for board in boards)
    assert attempts == {"a": 1, "b": 2, "c": 1, "d": 2}
    assert stats.complete


@pytest.mark.asyncio
async def test_a_board_failing_both_passes_is_reported_once_as_an_error():
    def fetch(slug):
        if slug == "b":
            raise _status_error(503)
        return []

    stats = source_stream.SourceFetchStats(source="greenhouse", configured_slugs=2)
    boards = [
        board
        async for board in source_stream.fetch_source_jobs_streamed(
            "Greenhouse",
            ["a", "b"],
            fetch,
            chunk_size=2,
            api_fetch_concurrency=2,
            not_found_cooldown_hours=1,
            stats=stats,
        )
    ]

    failed = [board for board in boards if board.error is not None]
    assert [board.slug for board in failed] == ["b"]
    assert failed[0].error["status_code"] == 503
    assert stats.fetch_errors == 1
    assert not stats.complete


@pytest.mark.asyncio
async def test_not_found_boards_are_not_retried_in_a_second_pass():
    attempts: dict[str, int] = {}

    def fetch(slug):
        attempts[slug] = attempts.get(slug, 0) + 1
        raise _status_error(404)

    boards = [board async for board in _stream(["gone"], fetch, chunk_size=1, concurrency=1)]

    assert attempts == {"gone": 1}
    assert boards[0].error["status_code"] == 404


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        ({"error_type": "http_error", "status_code": 429}, True),
        ({"error_type": "http_error", "status_code": 502}, True),
        ({"error_type": "transport_error", "status_code": None}, True),
        ({"error_type": "exception", "status_code": None}, False),
        ({"error_type": "http_error", "status_code": 403}, False),
        ({"error_type": "http_404", "status_code": 404}, False),
        ({"error_type": "http_404_confirmed", "status_code": 404}, False),
    ],
)
def test_transient_fetch_errors(error, expected):
    assert source_stream.is_transient_fetch_error({"step": "ingest", "source": "x", "slug": "s", **error}) is expected


@pytest.mark.asyncio
async def test_second_pass_is_skipped_when_most_of_the_source_failed():
    attempts: dict[str, int] = {}

    def fetch(slug):
        attempts[slug] = attempts.get(slug, 0) + 1
        if slug != "ok":
            raise _status_error(429)
        return []

    stats = source_stream.SourceFetchStats(source="greenhouse", configured_slugs=4)
    boards = [
        board
        async for board in source_stream.fetch_source_jobs_streamed(
            "Greenhouse",
            ["ok", "x", "y", "z"],
            fetch,
            chunk_size=4,
            api_fetch_concurrency=2,
            not_found_cooldown_hours=1,
            stats=stats,
        )
    ]

    assert attempts == {"ok": 1, "x": 1, "y": 1, "z": 1}
    assert sorted(board.slug for board in boards if board.error is not None) == ["x", "y", "z"]
    assert stats.fetch_errors == 3
    assert not stats.complete


@pytest.mark.asyncio
async def test_a_board_that_fails_to_normalize_is_not_retried():
    attempts: dict[str, int] = {}

    def fetch(slug):
        attempts[slug] = attempts.get(slug, 0) + 1
        if slug == "bad":
            raise KeyError("title")
        return []

    boards = [board async for board in _stream(["a", "bad", "c"], fetch, chunk_size=3, concurrency=1)]

    assert attempts == {"a": 1, "bad": 1, "c": 1}
    assert [board.slug for board in boards if board.error is not None] == ["bad"]


@pytest.mark.asyncio
async def test_board_fetches_run_on_their_own_threads_not_the_default_executor():
    """The default executor serves DNS lookups; sleeping fetch threads must not occupy it."""
    thread_names: set[str] = set()

    def fetch(slug):
        thread_names.add(threading.current_thread().name)
        return []

    boards = [board async for board in _stream(["a", "b", "c"], fetch, chunk_size=3, concurrency=2)]

    assert len(boards) == 3
    assert thread_names and all(name.startswith("ingest-greenhouse") for name in thread_names)


@pytest.mark.asyncio
async def test_dns_lookups_are_not_starved_by_blocked_fetches():
    release = threading.Event()

    def fetch(slug):
        release.wait(timeout=5)
        return []

    # More blocked fetches than the default executor's maximum of 32 workers,
    # so the check holds on any machine.
    stream = _stream([f"s{i}" for i in range(40)], fetch, chunk_size=40, concurrency=40)
    consumer = asyncio.create_task(anext(stream))
    try:
        await asyncio.sleep(0.05)  # every fetch thread is now blocked

        # loop.getaddrinfo runs on the default executor; it must not queue behind the fetches.
        await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo("localhost", 80), timeout=2)
    finally:
        release.set()
        await consumer
        await stream.aclose()


@pytest.mark.asyncio
async def test_board_result_carries_unchanged_postings_and_partial_flag():
    from pipeline.stages.ingest.sources.client_base import ListedJobs, PartialJobList

    results = {
        "skipped": ListedJobs([], unchanged_posting_ids=frozenset({"1"})),
        "failed": ListedJobs([], unchanged_posting_ids=frozenset({"1"}), failed_posting_ids=frozenset({"2"})),
        "partial": PartialJobList([]),
        "plain": [],
    }
    boards = {board.slug: board async for board in _stream(list(results), results.__getitem__, chunk_size=3, concurrency=3)}

    assert (boards["skipped"].unchanged_posting_ids, boards["skipped"].partial) == (frozenset({"1"}), False)
    assert (boards["partial"].unchanged_posting_ids, boards["partial"].partial) == (frozenset(), True)
    assert (boards["plain"].unchanged_posting_ids, boards["plain"].partial) == (frozenset(), False)
    assert (boards["failed"].partial, boards["failed"].failed_posting_ids) == (True, frozenset({"2"}))
    assert boards["skipped"].failed_posting_ids == frozenset()



@pytest.mark.asyncio
async def test_unchanged_postings_count_as_fetched_jobs():
    from pipeline.domain.sync_result import SourceFetchStats
    from pipeline.stages.ingest.sources.client_base import ListedJobs

    stats = SourceFetchStats(source="smartrecruiters", configured_slugs=1)
    jobs = ListedJobs([], unchanged_posting_ids=frozenset({"1", "2"}))
    stream = source_stream.fetch_source_jobs_streamed(
        "SmartRecruiters", ["acme"], lambda _slug: jobs, chunk_size=1, api_fetch_concurrency=1,
        not_found_cooldown_hours=1, stats=stats,
    )
    _ = [board async for board in stream]
    assert stats.jobs_fetched == 2


@pytest.mark.asyncio
async def test_settled_empty_boards_skip_fetch_until_refresh_day():
    from datetime import date, timedelta

    slugs = [f"empty-{i}" for i in range(40)] + ["active-1"]
    settled_empty = {f"empty-{i}": f"hash-{i}" for i in range(40)}
    fetched_by_day: list[set[str]] = []
    start = date(2026, 12, 18)

    for offset in range(7):
        fetched: set[str] = set()

        def fetch(slug: str) -> list:
            fetched.add(slug)
            return []

        boards = [
            board
            async for board in source_stream.fetch_source_jobs_streamed(
                "Workable",
                slugs,
                fetch,
                chunk_size=10,
                api_fetch_concurrency=2,
                not_found_cooldown_hours=1,
                settled_empty_boards=settled_empty,
                empty_board_refresh_days=7,
                today=start + timedelta(days=offset),
            )
        ]
        assert {board.slug for board in boards} == set(slugs)
        assert "active-1" in fetched
        skipped = [board for board in boards if board.unchanged_board_hash is not None]
        assert skipped
        for board in skipped:
            assert board.unchanged_board_hash == settled_empty[board.slug]
            assert board.unchanged_job_count == 0
            assert board.slug not in fetched
        fetched_by_day.append(fetched)

    # Every empty board is refreshed at least once over a 7-day window, and no day fetches all of them.
    refreshed_over_week = set().union(*fetched_by_day)
    assert set(settled_empty).issubset(refreshed_over_week)
    assert all(len(day) < len(slugs) for day in fetched_by_day)


@pytest.mark.asyncio
@pytest.mark.parametrize("refresh_days", [0, 1])
async def test_settled_empty_boards_not_skipped_when_disabled(refresh_days: int):
    from datetime import date

    fetched: list[str] = []
    boards = [
        board
        async for board in source_stream.fetch_source_jobs_streamed(
            "Workable",
            ["empty-a", "empty-b"],
            lambda slug: fetched.append(slug) or [],
            chunk_size=2,
            api_fetch_concurrency=1,
            not_found_cooldown_hours=1,
            settled_empty_boards={"empty-a": "h1", "empty-b": "h2"},
            empty_board_refresh_days=refresh_days,
            today=date(2026, 12, 18),
        )
    ]
    assert sorted(fetched) == ["empty-a", "empty-b"]
    assert all(board.unchanged_board_hash is None for board in boards)


@pytest.mark.asyncio
async def test_settled_dormant_boards_skip_and_preserve_job_counts_across_rotation():
    from datetime import date, timedelta

    from pipeline.domain.sync_result import SourceFetchStats

    slugs = [f"dormant-{i}" for i in range(30)] + ["recent-1"]
    dormant = {f"dormant-{i}": (f"hash-{i}", i + 1) for i in range(30)}
    fetched_by_day: list[set[str]] = []
    start = date(2026, 12, 20)

    for offset in range(10):
        fetched: set[str] = set()
        stats = SourceFetchStats(source="workable", configured_slugs=len(slugs))

        def fetch(slug: str) -> list:
            fetched.add(slug)
            return []

        boards = [
            board
            async for board in source_stream.fetch_source_jobs_streamed(
                "Workable",
                slugs,
                fetch,
                chunk_size=10,
                api_fetch_concurrency=2,
                not_found_cooldown_hours=1,
                stats=stats,
                settled_dormant_boards=dormant,
                dormant_board_refresh_days=10,
                today=start + timedelta(days=offset),
            )
        ]
        assert {board.slug for board in boards} == set(slugs)
        assert "recent-1" in fetched
        skipped = [board for board in boards if board.unchanged_board_hash is not None]
        assert skipped
        expected_skipped_jobs = sum(dormant[board.slug][1] for board in skipped)
        assert stats.jobs_fetched == expected_skipped_jobs
        for board in skipped:
            assert (board.unchanged_board_hash, board.unchanged_job_count) == dormant[board.slug]
            assert board.slug not in fetched
        fetched_by_day.append(fetched)

    refreshed_over_window = set().union(*fetched_by_day)
    assert set(dormant).issubset(refreshed_over_window)
    assert all(len(day) < len(slugs) for day in fetched_by_day)
