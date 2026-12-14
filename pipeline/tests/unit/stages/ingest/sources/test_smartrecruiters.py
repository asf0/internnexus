"""Unit tests for the SmartRecruiters adapter (paged listing + per-posting detail)."""

from __future__ import annotations

import httpx
import pytest

from pipeline.stages.ingest.sources.client_base import PartialJobList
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
    assert isinstance(jobs, PartialJobList)
