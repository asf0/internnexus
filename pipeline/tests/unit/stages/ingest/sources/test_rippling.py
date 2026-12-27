"""Unit tests for the Rippling adapter (listing + per-job detail)."""

from __future__ import annotations

from datetime import date

import httpx
import pytest

from pipeline.stages.ingest.sources.client_base import ListedJobs, failed_posting_ids, is_partial, unchanged_posting_ids
from pipeline.stages.ingest.sources.rippling import (
    RipplingClient,
    posting_id_from_apply_url,
    posting_signature,
)

BASE = "https://api.rippling.com/platform/api/ats/v1/board/acme/jobs"


def _listing():
    return [
        {
            "uuid": "u1",
            "name": "SWE Intern",
            "url": "https://ats.rippling.com/acme/jobs/u1",
            "workLocation": {"label": "Remote (US)"},
        },
        {
            "uuid": "u2",
            "name": "Closed",
            "url": "https://ats.rippling.com/acme/jobs/u2",
            "workLocation": {"label": "NYC"},
        },
    ]


def _detail():
    return {
        "name": "SWE Intern",
        "companyName": "Acme Corp",
        "description": {"company": "<p>About Acme.</p>", "role": "<p>The role.</p>"},
        "workLocations": ["Remote (United States)"],
        "employmentType": {"label": "INTERN"},
        "createdOn": "2026-10-31T14:35:30.079000-07:00",
    }


def test_rippling_hydrates_details_and_drops_closed_postings(fake_http) -> None:
    def router(url, params):
        return {BASE: (200, _listing()), f"{BASE}/u1": (200, _detail()), f"{BASE}/u2": (404, {})}[url]

    fake_http(router)
    with RipplingClient() as client:
        [job] = client.fetch_jobs("acme")

    assert job.source == "rippling"
    assert job.company == "Acme Corp"
    assert job.apply_url == "https://ats.rippling.com/acme/jobs/u1"
    assert job.description_text == "<p>The role.</p>\n\n<p>About Acme.</p>"
    assert job.location == "Remote (United States)"
    assert job.job_type == "internship"
    assert job.work_mode == "remote"
    assert job.posted_at is not None


def test_rippling_all_details_failing_fails_the_board(fake_http) -> None:
    def router(url, params):
        return {BASE: (200, _listing()), f"{BASE}/u1": (500, {}), f"{BASE}/u2": (403, {})}[url]

    fake_http(router)
    with RipplingClient() as client, pytest.raises(httpx.HTTPStatusError):
        client.fetch_jobs("acme")


def test_rippling_single_detail_failure_keeps_other_postings_and_marks_board_partial(fake_http) -> None:
    def router(url, params):
        return {BASE: (200, _listing()), f"{BASE}/u1": (200, _detail()), f"{BASE}/u2": (403, {})}[url]

    fake_http(router)
    with RipplingClient() as client:
        jobs = client.fetch_jobs("acme")
    assert [job.title for job in jobs] == ["SWE Intern"]
    assert isinstance(jobs, ListedJobs)
    assert is_partial(jobs) is True
    assert failed_posting_ids(jobs) == frozenset({"u2"})


def test_rippling_listing_404_propagates_for_cooldown(fake_http) -> None:
    fake_http(lambda url, params: (404, {}))
    with RipplingClient() as client, pytest.raises(httpx.HTTPStatusError) as excinfo:
        client.fetch_jobs("acme")
    assert excinfo.value.response.status_code == 404


def test_rippling_posting_id_from_apply_url() -> None:
    assert (
        posting_id_from_apply_url("https://ats.rippling.com/vulcanforms/jobs/7fdb3ecd-a0c7-434c-a90f-a03eec3e0fe1")
        == "7fdb3ecd-a0c7-434c-a90f-a03eec3e0fe1"
    )
    assert posting_id_from_apply_url("https://example.com/jobs/123") is None


def test_rippling_skips_unchanged_postings_and_hydrates_new_or_changed(fake_http) -> None:
    requested: list[str] = []

    def router(url, params):
        requested.append(url)
        if url == BASE:
            return 200, _listing()
        return 200, _detail()

    fake_http(router)
    known = {posting_signature("acme", "u1", "SWE Intern")}
    # Pick a day where u1 is not due for refresh
    day = date(2026, 12, 18)
    with RipplingClient() as client:
        client.set_known_postings(known, refresh_days=100, today=day)
        while client._due_for_refresh("u1"):
            day = date.fromordinal(day.toordinal() + 1)
            client.set_known_postings(known, refresh_days=100, today=day)
        jobs = client.fetch_jobs("acme")

    assert isinstance(jobs, ListedJobs)
    assert unchanged_posting_ids(jobs) == frozenset({"u1"})
    assert f"{BASE}/u1" not in requested
    assert f"{BASE}/u2" in requested
    assert len(jobs) == 1


def test_rippling_all_fetched_details_fail_preserves_unchanged_entries(fake_http) -> None:
    def router(url, params):
        if url == BASE:
            return 200, _listing()
        return 500, {}

    fake_http(router)
    known = {posting_signature("acme", "u1", "SWE Intern")}
    day = date(2026, 12, 18)
    with RipplingClient() as client:
        client.set_known_postings(known, refresh_days=100, today=day)
        while client._due_for_refresh("u1"):
            day = date.fromordinal(day.toordinal() + 1)
            client.set_known_postings(known, refresh_days=100, today=day)
        jobs = client.fetch_jobs("acme")

    assert isinstance(jobs, ListedJobs)
    assert list(jobs) == []
    assert unchanged_posting_ids(jobs) == frozenset({"u1"})
    assert failed_posting_ids(jobs) == frozenset({"u2"})


def test_rippling_quotes_listing_ids_in_detail_urls(fake_http) -> None:
    hostile = "u1/../../other?x=1#f"
    requested: list[str] = []

    def router(url, params):
        requested.append(url)
        if url == BASE:
            return 200, [{**_listing()[0], "uuid": hostile}]
        return 200, _detail()

    fake_http(router)
    with RipplingClient() as client:
        client.fetch_jobs("acme")

    [detail_url] = [url for url in requested if url != BASE]
    assert detail_url == f"{BASE}/u1%2F..%2F..%2Fother%3Fx%3D1%23f"


def test_rippling_intern_title_wins_over_the_employment_type() -> None:
    client = object.__new__(RipplingClient)
    detail = {**_detail(), "employmentType": {"label": "Full-Time"}}

    assert client._normalize_job("acme", _listing()[0], detail).job_type == "internship"
