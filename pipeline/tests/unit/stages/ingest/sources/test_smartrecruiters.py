"""Unit tests for the SmartRecruiters adapter (paged listing + per-posting detail)."""

from __future__ import annotations

import httpx
import pytest

from pipeline.stages.ingest.sources.client_base import failed_posting_ids, is_partial
from pipeline.stages.ingest.sources import smartrecruiters as sr
from pipeline.stages.ingest.sources.smartrecruiters import SmartRecruitersClient, SmartRecruitersListingTooLarge

BASE = "https://api.smartrecruiters.com/v1/companies/Acme/postings"


def _detail(posting_id: str, **location):
    return {
        "id": posting_id,
        "name": f"Intern {posting_id}",
        "company": {"name": "Acme Corp", "identifier": "Acme"},
        "location": {"city": "Portland", "region": "OR", "country": "us", "remote": False, "hybrid": False, **location},
        "releasedDate": "2026-05-16T22:08:22.000Z",
        "postingUrl": f"https://jobs.smartrecruiters.com/Acme/{posting_id}-intern",
        "applyUrl": f"https://jobs.smartrecruiters.com/Acme/{posting_id}-intern?oga=true",
        "typeOfEmployment": {"label": "Intern"},
        "jobAd": {
            "sections": {
                "companyDescription": {"title": "Company Description", "text": "<p>About.</p>"},
                "jobDescription": {"title": "Job Description", "text": "<p>Role.</p>"},
                "qualifications": {"title": "Qualifications", "text": ""},
            }
        },
    }


def test_smartrecruiters_pages_listing_and_hydrates_each_posting(fake_http, monkeypatch) -> None:
    monkeypatch.setattr(sr, "PAGE_LIMIT", 2)
    pages = {0: ["1", "2"], 2: ["3"]}
    listing_params = []

    def router(url, params):
        if url == BASE:
            listing_params.append(params)
            ids = pages[params["offset"]]
            return 200, {"offset": params["offset"], "totalFound": 3, "content": [{"id": i} for i in ids]}
        return 200, _detail(url.rsplit("/", 1)[1])

    fake_http(router)
    with SmartRecruitersClient() as client:
        jobs = client.fetch_jobs("Acme")

    assert [p["offset"] for p in listing_params] == [0, 2]
    assert [job.title for job in jobs] == ["Intern 1", "Intern 2", "Intern 3"]
    job = jobs[0]
    assert job.source == "smartrecruiters"
    assert job.company == "Acme Corp"
    assert job.apply_url == "https://jobs.smartrecruiters.com/Acme/1-intern"
    assert job.location == "Portland, OR, US"
    assert job.country == "US"
    assert job.description_text == (
        "<h3>Job Description</h3>\n<p>Role.</p>\n\n<h3>Company Description</h3>\n<p>About.</p>"
    )
    assert job.job_type == "internship"
    assert job.work_mode == "on_site"


def test_smartrecruiters_unknown_company_is_an_empty_board(fake_http) -> None:
    fake_http(lambda url, params: (200, {"offset": 0, "totalFound": 0, "content": []}))
    with SmartRecruitersClient() as client:
        assert client.fetch_jobs("Acme") == []


@pytest.mark.parametrize(("location", "mode"), [({"remote": True}, "remote"), ({"hybrid": True}, "hybrid")])
def test_smartrecruiters_work_mode_flags(fake_http, location, mode) -> None:
    def router(url, params):
        if url == BASE:
            return 200, {"totalFound": 1, "content": [{"id": "1"}]}
        return 200, _detail("1", **location)

    fake_http(router)
    with SmartRecruitersClient() as client:
        [job] = client.fetch_jobs("Acme")
    assert job.work_mode == mode


def test_smartrecruiters_listing_cap_fails_board_instead_of_truncating(fake_http, monkeypatch) -> None:
    monkeypatch.setattr(sr, "MAX_PAGES", 2)
    monkeypatch.setattr(sr, "PAGE_LIMIT", 1)
    counter = iter(range(1000))
    fake_http(lambda url, params: (200, {"totalFound": 10_000, "content": [{"id": str(next(counter))}]}))
    with SmartRecruitersClient() as client, pytest.raises(SmartRecruitersListingTooLarge):
        client.fetch_jobs("Acme")


def test_smartrecruiters_keeps_paging_when_total_found_is_missing(fake_http, monkeypatch) -> None:
    monkeypatch.setattr(sr, "PAGE_LIMIT", 2)
    pages = {0: ["1", "2"], 2: ["3", "4"], 4: []}

    def router(url, params):
        if url == BASE:
            return 200, {"content": [{"id": i} for i in pages[params["offset"]]]}
        return 200, _detail(url.rsplit("/", 1)[1])

    fake_http(router)
    with SmartRecruitersClient() as client:
        assert len(client.fetch_jobs("Acme")) == 4


def test_smartrecruiters_persistent_detail_errors_keep_the_rest_and_mark_board_partial(fake_http) -> None:
    def router(url, params):
        if url == BASE:
            return 200, {"totalFound": 3, "content": [{"id": i} for i in ("1", "2", "3")]}
        return (403, {}) if url.endswith(("/1", "/2")) else (200, _detail("3"))

    fake_http(router)
    with SmartRecruitersClient() as client:
        jobs = client.fetch_jobs("Acme")
    assert len(jobs) == 1
    assert is_partial(jobs)
    assert failed_posting_ids(jobs) == frozenset({"1", "2"})


def test_smartrecruiters_parallel_listing_preserves_order_and_propagates_page_error(fake_http, monkeypatch) -> None:
    monkeypatch.setattr(sr, "PAGE_LIMIT", 2)
    pages = {0: ["1", "2"], 2: ["3", "4"], 4: ["5", "6"]}

    def router(url, params):
        if url == BASE:
            ids = pages[params["offset"]]
            return 200, {"offset": params["offset"], "totalFound": 6, "content": [{"id": i} for i in ids]}
        return 200, _detail(url.rsplit("/", 1)[1])

    fake_http(router)
    with SmartRecruitersClient() as client:
        jobs = client.fetch_jobs("Acme")
    assert [job.title for job in jobs] == [f"Intern {i}" for i in range(1, 7)]

    def failing_router(url, params):
        if url == BASE and params["offset"] == 2:
            return 500, {}
        return router(url, params)

    fake_http(failing_router)
    with SmartRecruitersClient() as client, pytest.raises(httpx.HTTPStatusError):
        client.fetch_jobs("Acme")


# --- skipping unchanged postings --------------------------------------------

from datetime import date, datetime, timezone  # noqa: E402

from pipeline.stages.ingest.sources.client_base import (  # noqa: E402
    ListedJobs,
    unchanged_posting_ids,
)
from pipeline.stages.ingest.sources.smartrecruiters import (  # noqa: E402
    posting_id_from_apply_url,
    posting_signature,
)

RELEASED = "2026-05-16T22:08:22.000Z"
#: As stored in ``jobs.posted_at``.
STORED_RELEASED = datetime(2026, 5, 16, 22, 8, 22, tzinfo=timezone.utc)
TODAY = date(2026, 12, 15)
#: A refresh period so long that no posting in these tests is due (a posting is
#: due when crc32("<id>:<day>") is a multiple of it).
NEVER_DUE = 2**31 - 1


def _listed(posting_id: str, name: str | None = None, released: str = RELEASED) -> dict:
    return {"id": posting_id, "name": name or f"Intern {posting_id}", "releasedDate": released}


def _known(*posting_ids: str) -> set[int]:
    return {posting_signature("Acme", i, STORED_RELEASED, f"Intern {i}") for i in posting_ids}


def _router(listing: list[dict], requested: list[str]):
    def router(url, params):
        if url == BASE:
            return 200, {"totalFound": len(listing), "content": listing}
        posting_id = url.rsplit("/", 1)[1]
        requested.append(posting_id)
        return 200, _detail(posting_id)

    return router


def test_unchanged_postings_are_not_fetched_again(fake_http) -> None:
    requested: list[str] = []
    fake_http(_router([_listed("1"), _listed("2"), _listed("3")], requested))
    with SmartRecruitersClient() as client:
        client.set_known_postings(_known("1", "2"), refresh_days=NEVER_DUE, today=TODAY)
        jobs = client.fetch_jobs("Acme")

    assert requested == ["3"]
    assert [job.title for job in jobs] == ["Intern 3"]
    assert isinstance(jobs, ListedJobs)
    assert unchanged_posting_ids(jobs) == frozenset({"1", "2"})
    assert not is_partial(jobs)


def test_renamed_or_re_released_postings_are_fetched(fake_http) -> None:
    requested: list[str] = []
    listing = [_listed("1", name="Senior Intern 1"), _listed("2", released="2026-06-01T00:00:00.000Z"), _listed("3")]
    fake_http(_router(listing, requested))
    with SmartRecruitersClient() as client:
        client.set_known_postings(_known("1", "2", "3"), refresh_days=NEVER_DUE, today=TODAY)
        jobs = client.fetch_jobs("Acme")

    assert sorted(requested) == ["1", "2"]
    assert unchanged_posting_ids(jobs) == frozenset({"3"})


def test_a_known_posting_on_another_board_is_fetched(fake_http) -> None:
    requested: list[str] = []
    fake_http(_router([_listed("1")], requested))
    with SmartRecruitersClient() as client:
        client.set_known_postings(
            {posting_signature("Other", "1", STORED_RELEASED, "Intern 1")}, refresh_days=NEVER_DUE, today=TODAY
        )
        jobs = client.fetch_jobs("Acme")

    assert requested == ["1"]
    assert not isinstance(jobs, ListedJobs)


@pytest.mark.parametrize("days_between_runs", [1, 7])
def test_each_run_refreshes_a_different_seventh_of_unchanged_postings(fake_http, days_between_runs) -> None:
    ids = [str(744000000000000 + i) for i in range(700)]
    known = _known(*ids)
    refreshed: list[set[str]] = []
    for run in range(4):
        requested: list[str] = []
        fake_http(_router([_listed(i) for i in ids], requested))
        with SmartRecruitersClient() as client:
            client.set_known_postings(
                known, refresh_days=7, today=date.fromordinal(TODAY.toordinal() + run * days_between_runs)
            )
            jobs = client.fetch_jobs("Acme")
        refreshed.append(set(requested))
        assert len(jobs) + len(unchanged_posting_ids(jobs)) == len(ids)

    # About 100 of 700 per run, and not the same ones on a weekly schedule.
    assert all(60 <= len(run) <= 140 for run in refreshed), [len(run) for run in refreshed]
    assert all(len(refreshed[0] & later) < 40 for later in refreshed[1:])


def test_a_run_refetches_the_same_postings_when_resumed_the_same_day(fake_http) -> None:
    ids = [str(i) for i in range(200)]
    runs = []
    for _ in range(2):
        requested: list[str] = []
        fake_http(_router([_listed(i) for i in ids], requested))
        with SmartRecruitersClient() as client:
            client.set_known_postings(_known(*ids), refresh_days=7, today=TODAY)
            client.fetch_jobs("Acme")
        runs.append(set(requested))
    assert runs[0] == runs[1]


def test_failing_details_beside_unchanged_postings_do_not_fail_the_board(fake_http) -> None:
    def router(url, params):
        if url == BASE:
            return 200, {"totalFound": 2, "content": [_listed("1"), _listed("2")]}
        return 403, {}

    fake_http(router)
    with SmartRecruitersClient() as client:
        client.set_known_postings(_known("1"), refresh_days=NEVER_DUE, today=TODAY)
        jobs = client.fetch_jobs("Acme")

    assert list(jobs) == []
    assert unchanged_posting_ids(jobs) == frozenset({"1"})
    assert is_partial(jobs)
    assert failed_posting_ids(jobs) == frozenset({"2"})


def test_failing_details_with_nothing_skipped_still_fail_the_board(fake_http) -> None:
    def router(url, params):
        if url == BASE:
            return 200, {"totalFound": 1, "content": [_listed("1")]}
        return 403, {}

    fake_http(router)
    with SmartRecruitersClient() as client:
        client.set_known_postings(set(), refresh_days=NEVER_DUE, today=TODAY)
        with pytest.raises(httpx.HTTPStatusError):
            client.fetch_jobs("Acme")


@pytest.mark.parametrize("refresh_days", [0, 1])
def test_refresh_days_of_one_or_less_fetches_every_posting(fake_http, refresh_days) -> None:
    requested: list[str] = []
    fake_http(_router([_listed("1"), _listed("2")], requested))
    with SmartRecruitersClient() as client:
        client.set_known_postings(_known("1", "2"), refresh_days=refresh_days, today=TODAY)
        jobs = client.fetch_jobs("Acme")

    assert sorted(requested) == ["1", "2"]
    assert not isinstance(jobs, ListedJobs)


def test_cleared_known_postings_fetch_everything(fake_http) -> None:
    requested: list[str] = []
    fake_http(_router([_listed("1")], requested))
    with SmartRecruitersClient() as client:
        client.set_known_postings(_known("1"), refresh_days=NEVER_DUE, today=TODAY)
        client.clear_known_postings()
        client.fetch_jobs("Acme")

    assert requested == ["1"]


def test_failed_details_beside_unchanged_postings_mark_the_board_partial(fake_http) -> None:
    def router(url, params):
        if url == BASE:
            return 200, {"totalFound": 3, "content": [_listed("1"), _listed("2"), _listed("3")]}
        return (403, {}) if url.endswith("/2") else (200, _detail(url.rsplit("/", 1)[1]))

    fake_http(router)
    with SmartRecruitersClient() as client:
        client.set_known_postings(_known("1"), refresh_days=NEVER_DUE, today=TODAY)
        jobs = client.fetch_jobs("Acme")

    assert [job.title for job in jobs] == ["Intern 3"]
    assert unchanged_posting_ids(jobs) == frozenset({"1"})
    assert is_partial(jobs)
    assert failed_posting_ids(jobs) == frozenset({"2"})


def test_stored_job_and_listing_produce_the_same_signature() -> None:
    # posted_at comes back from PostgreSQL with microseconds; the listing has ms.
    stored = posting_signature("Acme", "7", datetime(2026, 5, 16, 22, 8, 22, 310000, tzinfo=timezone.utc), "Intern")
    listed = posting_signature("Acme", "7", sr.parse_iso_datetime("2026-05-16T22:08:22.310Z"), " Intern\x00 ")
    assert stored == listed
    assert posting_signature("Acme", "7", None, "Intern") != stored


@pytest.mark.parametrize(
    ("url", "posting_id"),
    [
        ("https://jobs.smartrecruiters.com/Acme/744000012345678-software-intern", "744000012345678"),
        ("https://jobs.smartrecruiters.com/ArtechInformationSystemLLC/89128433-sql-server-developer", "89128433"),
        ("https://jobs.smartrecruiters.com/Acme/744000012345678", "744000012345678"),
        ("https://jobs.smartrecruiters.com/Acme/not-a-posting", None),
        ("https://example.com/Acme/744000012345678-intern", None),
    ],
)
def test_posting_id_from_apply_url(url, posting_id) -> None:
    assert posting_id_from_apply_url(url) == posting_id


def test_smartrecruiters_quotes_listing_ids_in_detail_urls(fake_http) -> None:
    hostile = "1/../../other?x=1"
    requested: list[str] = []

    def router(url, params):
        requested.append(url)
        if url == BASE:
            return 200, {"offset": 0, "totalFound": 1, "content": [{"id": hostile, "name": "SWE Intern"}]}
        return 404, {}

    fake_http(router)
    with SmartRecruitersClient() as client:
        client.fetch_jobs("Acme")

    assert [url for url in requested if url != BASE] == [f"{BASE}/1%2F..%2F..%2Fother%3Fx%3D1"]


def test_smartrecruiters_intern_title_wins_over_the_employment_type() -> None:
    client = object.__new__(SmartRecruitersClient)
    detail = {**_detail("1"), "typeOfEmployment": {"label": "Full-time"}}

    assert client._normalize_job("Acme", detail).job_type == "internship"


def test_detail_window_refills_while_first_request_is_pending(monkeypatch) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from pipeline.stages.ingest.sources import client_base

    release_first = Event()
    submitted = normalized = peak = 0

    class TrackingExecutor(ThreadPoolExecutor):
        def submit(self, *args, **kwargs):
            nonlocal submitted, peak
            submitted += 1
            peak = max(peak, submitted - normalized)
            return super().submit(*args, **kwargs)

    class Client(SmartRecruitersClient):
        detail_concurrency = 2

        def _list_postings(self, company_slug):
            return [{"id": str(i)} for i in range(40)]

        def _get_json(self, url):
            posting_id = url.rsplit("/", 1)[1]
            if posting_id == "0":
                assert release_first.wait(timeout=5)
            return _detail(posting_id)

        def _normalize_job(self, company_slug, detail):
            nonlocal normalized
            normalized += 1
            if detail["id"] == "5":
                release_first.set()
            return super()._normalize_job(company_slug, detail)

    monkeypatch.setattr(client_base, "ThreadPoolExecutor", TrackingExecutor)
    with Client() as client:
        jobs = client.fetch_jobs("Acme")
    assert [job.title for job in jobs] == [f"Intern {i}" for i in range(40)]
    assert peak == 2 * Client.detail_concurrency


def test_malformed_and_gone_details_are_skipped_across_windows(fake_http) -> None:
    def router(url, params):
        if url == BASE:
            return 200, {"totalFound": 40, "content": [_listed(str(i)) for i in range(40)]}
        posting_id = url.rsplit("/", 1)[1]
        if posting_id in {"1", "18"}:
            return 410, {}
        if posting_id == "30":
            return 200, {"name": 42}
        if posting_id == "38":
            return 403, {}
        return 200, _detail(posting_id)

    fake_http(router)
    with SmartRecruitersClient() as client:
        jobs = client.fetch_jobs("Acme")
    assert [job.title for job in jobs] == [f"Intern {i}" for i in range(40) if i not in {1, 18, 30, 38}]
    assert failed_posting_ids(jobs) == frozenset({"38"})
