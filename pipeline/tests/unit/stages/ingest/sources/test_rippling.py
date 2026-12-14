"""Unit tests for the Rippling adapter (listing + per-job detail)."""

from __future__ import annotations

import httpx
import pytest

from pipeline.stages.ingest.sources.client_base import PartialJobList
from pipeline.stages.ingest.sources.rippling import RipplingClient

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
    assert isinstance(jobs, PartialJobList)


def test_rippling_listing_404_propagates_for_cooldown(fake_http) -> None:
    fake_http(lambda url, params: (404, {}))
    with RipplingClient() as client, pytest.raises(httpx.HTTPStatusError) as excinfo:
        client.fetch_jobs("acme")
    assert excinfo.value.response.status_code == 404
